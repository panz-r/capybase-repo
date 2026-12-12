"""Whether the journal keeps an ask and its reply — enabled, and storing
prompts — was written as the same two-field test at six seats: five in the
orchestrator and one the two reopen rungs shared. One function answers it
now, and one wrapper asks it for every seat: the round store lives at the
chokepoint (orchestrator.round_complete), not at each seat."""
from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace as NS


def test_the_journal_keeps_a_round_only_when_enabled_and_storing_prompts():
    from capybase.journal import keeps_rounds
    assert keeps_rounds(NS(enabled=True, store_prompts=True)) is True
    for jcfg in (NS(enabled=False, store_prompts=True),
                 NS(enabled=True, store_prompts=False),
                 NS(), None):
        assert keeps_rounds(jcfg) is False, jcfg


def test_every_seat_asks_that_function():
    from capybase import orchestrator, reopen_common
    for mod in (orchestrator, reopen_common):
        reads = [n for n in ast.walk(ast.parse(inspect.getsource(mod)))
                 if isinstance(n, ast.Attribute) and n.attr == "store_prompts"]
        assert reads == [], mod.__name__
    # the chokepoint's own gate, and the unit loop's prompt-mirror flag
    # (a read of the setting, not a store seat). Every store seat — the
    # splice, the block capture, the region round, the micro patch, the
    # adjudication, the component merge, the reopen rungs — asks it
    # through round_complete.
    assert inspect.getsource(orchestrator).count("keeps_rounds(") == 2
    assert "keep_round" not in inspect.getsource(reopen_common)
