"""Whether the journal keeps an ask and its reply — enabled, and storing
prompts — was written as the same two-field test at six seats: five in the
orchestrator and one the two reopen rungs share. One function answers it
now; a seat that reads the setting asks it."""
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
    # the splice prompt and reply, the block-capture prompt, the unit
    # loop's flag, and — since the four model rounds persist their
    # asks — the region round's, the micro patch's, the adjudication's
    # and the component merge's prompt and response stores (eight);
    # and the rungs' shared record
    assert inspect.getsource(orchestrator).count("keeps_rounds(") == 12
    assert "keeps_rounds(" in inspect.getsource(reopen_common)
