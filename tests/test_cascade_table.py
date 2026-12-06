"""A mechanism joins the cascade in one place. Each was written into four:
v0's switch-and-method table, the learned dispatch's name map, v1's eligible
set and its order. A name added to one and not the others let the learned
router dispatch a mechanism the cascade had switched off. One tuple names the
cascade now, and the tables read it."""
from __future__ import annotations

import inspect
from types import SimpleNamespace as NS


def _stand_in():
    """An orchestrator with nothing but a config and the cascade's methods,
    each answering its own name."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    orch = NS(config=Config())
    for _name, _attempt, _switch, method in _rows():
        setattr(orch, method, (lambda unit, m=method: m))
    table = Orchestrator.__dict__["_v0_cascade_fn"]
    orch._v0_cascade_fn = lambda name: table(orch, name)
    return orch, table


def _on(orch, switch) -> bool:
    """Whether a row's switch reads on: always, for a row without one."""
    if switch is None:
        return True
    section, attr, default = switch
    return bool(getattr(getattr(orch.config, section), attr, default))


def _rows():
    from capybase import orchestrator as mod
    return mod._CASCADE


def test_one_tuple_names_the_cascade_in_v0s_order():
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    rows = _rows()
    assert [name for name, _a, _s, _m in rows] == [
        "empty_side_fragment", "docs_union", "list_union", "framed_union",
        "combination_search", "source_portfolio"]
    # the portfolio's attempts are journaled under another spelling
    assert [attempt for _n, attempt, _s, _m in rows] == [
        "empty_side_fragment", "docs_union", "list_union", "framed_union",
        "combination_search", "source_candidate_portfolio"]
    for _name, _attempt, switch, method in rows:
        assert callable(getattr(Orchestrator, method)), method
        if switch is not None:
            section, attr, default = switch
            # the switch's home is a section of the config
            assert hasattr(Config(), section), section
            # and it names a field that section defines. A switch
            # naming a deleted flag reads its fallback for good: the
            # combination search's flag went out as always-on, and the
            # row's fallback was off.
            assert attr in type(getattr(Config(), section)).model_fields, (section, attr)


def test_v0s_table_and_v1s_eligible_set_read_the_tuple():
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    orch, table = _stand_in()
    for name, _attempt, switch, method in _rows():
        # the method while its switch reads on, None while it reads off
        assert table(orch, name) is (getattr(orch, method) if _on(orch, switch) else None)
    assert table(orch, "structural_resolve") is None    # not a cascade mechanism
    assert table(orch, "no_such_mechanism") is None

    def eligible():
        return Orchestrator.__dict__["_v1_eligible_mechanisms"](orch)

    assert eligible() == [attempt for name, attempt, switch, _m in _rows()
                          if _on(orch, switch)]
    # a switch turned either way moves its mechanism in and out of both
    orch.config.future.enable_docs_union = False
    assert table(orch, "docs_union") is None
    assert "docs_union" not in eligible()
    # the combination search has no switch: its flag was deleted as
    # graduated, and under the shipped config nothing turns it off
    assert table(orch, "combination_search") is orch._try_combination_search
    assert "combination_search" in eligible()


def test_a_snapshot_ranking_the_combination_search_first_dispatches_it():
    """The learned tier's dispatch, up to the cascade's bracket: over the
    eligible set the snapshot ranks, the first name not doctrine-skipped
    is dispatched through the mechanism's own method."""
    from capybase.orchestrator import Orchestrator
    orch, _table = _stand_in()
    sent = []
    orch._v1_eligible_mechanisms = lambda: (
        Orchestrator.__dict__["_v1_eligible_mechanisms"](orch))
    orch._cascade_mechanism = lambda name, fn, unit: sent.append((name, fn))
    orch._routing_state_key = lambda unit: "state"
    orch.journal = NS(emit=lambda *a, **k: None)
    orch.step = 0
    orch._v1_snapshot = {
        "mechanisms": {"combination_search": {
            "solve_rate": 0.9, "p90_wall_ms": 1.0, "n": 5}},
        "global": {"solve_rate": 0.1, "p90_wall_ms": 1.0}}
    snap = orch._v1_snapshot
    Orchestrator.__dict__["_learned_route_first"](
        orch, NS(path="a/b.py"), snap)
    assert sent == [("combination_search", orch._try_combination_search)]


def test_the_learned_dispatch_reads_the_tuple_too():
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    assert "_reverse = {attempt: name for name, attempt" in src
