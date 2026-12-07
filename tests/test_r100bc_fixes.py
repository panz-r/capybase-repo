"""TRIAL-R100's commissioned fixes b and c, pinned.

R100-b (duckdb-0497 and once more on R100): D's question context blew
the decision seat's transport cap (``max_context_items`` = 12; the
template-chain class carried 24) and the ask ABSTAINED with
``too_many_context_items`` on exactly the band the seat judges. The
builder now allocates to fit; the trim count rides the verdict line.

R100-c (cython-0153): the py_compile tail names a TMP file
("(tmpehqwng3l.py, line 1414)") — the model cannot map that onto its
own text, and the retry reproduced the IDENTICAL IndentationError.
The syntax failure now quotes the offending line ±2 from the spliced
buffer, verbatim in the feedback.
"""

from capybase.blame_screen import _build_question
from capybase.resolution_engine import _render_failure
from capybase.verification import VerificationFailure

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit)
from capybase.config import ValidationConfig
from capybase.verification import (
    PythonSyntaxValidator, VerificationContext)

_VERDICT = {"why": "files_outside_no_symbols", "symbols": []}


# ------------------------------------------------------- R100-b (the trim)

def test_r100b_the_template_chain_shape_fits_the_cap():
    """THE 0497 SHAPE: 12 diag lines + merged + 4 parent digests (24
    items before) — now within the seat's 12, with the trim count on
    the verdict line (the note never costs an item)."""
    diag = [f"stl_construct.h:133:7: invalid conversion {i}"
            for i in range(12)]
    q = _build_question(diag, ["a.cpp"], ["int x;"], ["int a;"] * 4,
                        _VERDICT)
    assert len(q.context) <= 12
    v = next(ln for ln in q.context if "DECLINED" in ln)
    assert "trimmed" in v
    # the ladder line survived (the load-bearing framing)
    assert any("what the ladder would try" in ln for ln in q.context)


def test_r100b_small_shapes_do_not_trim():
    diag = ["a.cpp:1:1: error: x", "a.cpp:2:1: error: y"]
    q = _build_question(diag, ["a.cpp"], ["int x;"],
                        ["int a;", "int b;"], _VERDICT)
    assert len(q.context) <= 12
    assert not any("trimmed" in ln for ln in q.context)
    assert any(ln.strip().startswith("a.cpp:1") for ln in q.context)


def test_r100b_unused_digest_slots_return_to_the_diag_budget():
    """No digests (the starved-evidence shape): the diag budget grows
    and the cap still holds."""
    diag = [f"e{i}.cpp:1:1: error: {i}" for i in range(12)]
    q = _build_question(diag, ["a.cpp"], [], [], _VERDICT)
    assert len(q.context) <= 12
    kept = sum(1 for ln in q.context if "error:" in ln)
    assert kept > 4  # the reclaimed slots carried more evidence


# ------------------------------------------------- R100-c (the counterexample)

def _unit(worktree, span=(1, 5)):
    S = lambda l, t: ConflictSide(label=l, text=t)  # noqa: E731
    return ConflictUnit(
        session_id="s", step_index=1, path="t.py", language="python",
        unit_id="t.py:1:5", unit_kind="text_marker_block",
        base=S("BASE", "x = 1\n"), current=S("CURRENT_UPSTREAM_SIDE", "x = 1\n"),
        replayed=S("REPLAYED_COMMIT_SIDE", "x = 1\n"),
        original_worktree_text=worktree, marker_span=span,
        structural_metadata={})


def _cand(text):
    return CandidateResolution(
        candidate_id="c", unit_id="t.py:1:5", model_name="m",
        prompt_version="v", resolved_text=text)


def _verify(v, unit, cand):
    return v.verify(VerificationContext(
        unit=unit, candidate=cand,
        config=ValidationConfig(), repo_root=""))


def test_the_builders_cap_is_the_configs_default():
    """The builder sizes D's question to the transport's cap, and wrote
    the cap as a literal of its own with a comment naming the
    transport's module as its home. The cap is a config field; the
    builder reads its default from the class now, so the two cannot
    drift. It fits the DEFAULT, by design: a cap raised in a config is
    under-filled, the safe direction."""
    import inspect

    from capybase import blame_screen
    from capybase.config import SystemOneConfig

    assert "_MAX_CONTEXT_ITEMS = 12" not in inspect.getsource(blame_screen)
    assert "decisions.py's" not in inspect.getsource(blame_screen)
    assert (blame_screen._MAX_CONTEXT_ITEMS
            == SystemOneConfig().max_context_items == 12)


def test_r100c_indent_failure_carries_the_offending_source():
    """THE 0153 SHAPE: an unexpected-indent candidate — the failure's
    detail carries the offending line ±2 from the candidate AS
    VALIDATED (the > line is the cited one)."""
    v = PythonSyntaxValidator()
    unit = _unit("def f():\n<<<<<<<\n    return 1\n=======\n"
                 "    return 2\n>>>>>>>\n")
    cand = _cand("    return 1\n        return 2\n")  # bad indent
    res = _verify(v, unit, cand)
    assert not res.passed
    win = res.detail.get("offending_source")
    assert win, res.detail
    lines = win.split("\n")
    assert any(ln.startswith(">") for ln in lines)
    assert any("return" in ln for ln in lines)
    assert all(len(ln) <= 130 for ln in lines)


def test_r100c_the_renderer_quotes_the_window_verbatim():
    """The feedback block carries the window UNTRUNCATED (the generic
    200-char value cut would have halved it — the window IS the
    counterexample)."""
    f = VerificationFailure(
        validator="python_syntax", severity="error",
        message="Sorry: IndentationError: unexpected indent "
                "(tmpehqwng3l.py, line 1414)",
        detail={"offending_source":
                ">1414|     return await anext(agen)\n 1415| except "
                "StopAsyncIteration:\n 1416|     break",
                "diagnostic": "Sorry: IndentationError..."})
    out = _render_failure(f)
    assert "the offending source" in out
    assert ">1414|     return await anext(agen)" in out
    # the generic key-value dump does not duplicate the window (the
    # message's own "line 1414" reference is the diagnostic, not a dup)
    assert "offending_source:" not in out
    assert out.count(">1414|") == 1


def test_r100c_a_passing_candidate_carries_no_window():
    v = PythonSyntaxValidator()
    unit = _unit("def f():\n<<<<<<<\n    return 1\n=======\n"
                 "    return 2\n>>>>>>>\n")
    res = _verify(v, unit, _cand("    return 1\n"))
    assert res.passed
    assert not (res.detail or {}).get("offending_source")
