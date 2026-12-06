"""A reply the server cut off is never judged as an answer. The finish
reasons that mean a cut — the token budget spent, the server's own cap, a
content filter — are named by one constant, the adapter's, and every seat
that reads a finish reason reads that one. Five seats each wrote the tuple
themselves; a reason added at one and not the others would have let a cut
reply through at the others."""
from __future__ import annotations

import inspect


def test_the_constant_names_the_three_finishes():
    from capybase.adapters.llm_openai import TRUNCATED_FINISH
    assert TRUNCATED_FINISH == ("length", "max_tokens", "content_filter")


def test_every_seat_that_reads_a_finish_reason_reads_that_constant():
    from capybase import arity_repair, orchestrator, side_take_reopen
    for mod in (arity_repair, side_take_reopen):
        src = inspect.getsource(mod)
        assert '"content_filter"' not in src, mod.__name__
        assert "TRUNCATED_FINISH" in src, mod.__name__
    src = inspect.getsource(orchestrator)
    assert '"content_filter"' not in src
    # the import, and the three seats: the cross-merge, the merge, the weave
    assert src.count("TRUNCATED_FINISH") == 4
