"""A reply the server cut off is never judged as an answer. The finish
reasons that mean a cut — the token budget spent, the server's own cap, a
content filter — are named by one constant, the adapter's, and every seat
that reads a finish reason reads that one. Five seats each wrote the tuple
themselves; a reason added at one and not the others would have let a cut
reply through at the others.

Eight more seats compared with the bare length reason. Two of them decide
what a cut is, and the rest read the reason beside the kind those two set:
the adapter passes a server's finish_reason through verbatim, so a reply
cut with the server's own cap or a content filter was never a cut anywhere
— no salvage, no halved-prompt retry, no re-arm, and a calibration rung
that read as a success.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace as NS


def test_the_constant_names_the_three_finishes():
    from capybase.adapters.llm_openai import TRUNCATED_FINISH
    assert TRUNCATED_FINISH == ("length", "max_tokens", "content_filter")


def test_every_seat_that_reads_a_finish_reason_reads_that_constant():
    from capybase import (
        orchestrator,
        probes,
        resolution_engine,
        side_take_reopen,
    )
    for mod in (side_take_reopen, probes, resolution_engine):
        src = inspect.getsource(mod)
        assert '"content_filter"' not in src, mod.__name__
        assert "TRUNCATED_FINISH" in src, mod.__name__
    src = inspect.getsource(orchestrator)
    assert '"content_filter"' not in src
    # the import, the recovery strategy's docstring, and five seats: the
    # cross-merge, the merge, the weave, the recovery strategy, the
    # iteration's temperature
    assert src.count("TRUNCATED_FINISH") == 7


def test_a_cut_under_either_other_spelling_is_a_cut_where_it_is_decided():
    """The seats that decide what a cut is compared with the bare length
    reason. The recovery prompt named such a reply no failure, and the
    reduced-context strategy did not arm for it."""
    from capybase.adapters.llm_openai import TRUNCATED_FINISH
    from capybase.orchestrator import _recovery_strategy_for
    from capybase.resolution_engine import _prev_failure_bullet
    from capybase.verification import _ENGINE_FAILURE_WORDS
    for finish in TRUNCATED_FINISH:
        cut = NS(finish_reason=finish, failure_kind="", needs_human=False)
        assert _prev_failure_bullet(cut) == (
            f"- (the previous attempt returned "
            f"{_ENGINE_FAILURE_WORDS['truncated']})"), finish
        assert _recovery_strategy_for(1, cut) == "reduced_context", finish


def test_the_words_name_every_cut_reason():
    """The recovery bullet described a cut reply as cut at the length
    limit. That is one of the three reasons a cut arrives under: a
    reply stopped by the server's own cap or by a content filter was
    told to the model as something else."""
    from capybase.adapters.llm_openai import TRUNCATED_FINISH
    from capybase.verification import _ENGINE_FAILURE_WORDS

    words = _ENGINE_FAILURE_WORDS["truncated"]
    for finish in TRUNCATED_FINISH:
        assert finish in words, finish
    assert "length limit" not in words


def _names_length(node: ast.expr) -> bool:
    """Whether an operand of a comparison is the bare length reason — on
    its own, or in a literal tuple, list or set."""
    if isinstance(node, ast.Constant):
        return node.value == "length"
    return isinstance(node, (ast.Tuple, ast.List, ast.Set)) and any(
        isinstance(e, ast.Constant) and e.value == "length" for e in node.elts)


def test_no_seat_compares_a_finish_reason_with_the_bare_length_reason():
    """The readers beside the deciding seats kept their own comparison
    with the bare reason, and a later seat could have written it again.
    The census reads every module of the package: the length reason is
    compared with the constant or with nothing."""
    import capybase
    compared: list[str] = []
    for path in sorted(Path(capybase.__file__).parent.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare) and any(
                    _names_length(side)
                    for side in [node.left, *node.comparators]):
                compared.append(f"{path.name}:{node.lineno}")
    assert compared == []
