"""The dead-statement repair arm (S28-102 TASK 3, built S28-133).

A stacked-return merge — a small model emits both sides' return statements
one after the other — hard-fails the whole-file ``unreachable_code``
validator (Phase 2 verify_file; the per-unit gate never sees it). The
repair arm deletes the flagged dead statements mechanically — zero model
calls — instead of burning CEGIS retries on a failure the model must
infer. Pins:

- the spans core reports whole-statement line ranges (multi-line calls);
- the core deletes exactly the flagged statements, refuses a deletion
  that would empty the file, and must clear the detector completely;
- the whole-file repair beam rung lands the repaired candidate;
- the RiskEngine path is out of scope here (the ceiling tests in
  test_routing.py cover the sampling interplay).
"""

from __future__ import annotations

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure,
)
from capybase.verification import (
    _py_unreachable_code, _py_unreachable_spans, whole_file_dead_code_repair,
)


# ---------------------------------------------------------------------------
# Spans core + wrapper compatibility
# ---------------------------------------------------------------------------


def test_spans_report_whole_statement_ranges():
    source = (
        "def f():\n"
        "    return 'hi'\n"
        "    x = call(\n"
        "        1, 2,\n"
        "    )\n"
        "    return 'howdy'\n"
    )
    # BOTH trailing statements are dead, each reported as a whole-statement
    # span (the multi-line call is one span, not three fragments).
    assert _py_unreachable_spans(source) == [
        ("f", "return", 3, 5), ("f", "return", 6, 6)]


def test_wrapper_keeps_3tuple_shape():
    source = "def f():\n    return 'hi'\n    x = 1\n"
    assert _py_unreachable_code(source) == [("f", "return", 3)]
    assert _py_unreachable_code("def f():\n    pass\n") == []


# ---------------------------------------------------------------------------
# The whole-file core
# ---------------------------------------------------------------------------


def _failure(line: int) -> VerificationFailure:
    return VerificationFailure(
        validator="unreachable_code", severity="error",
        message=f"line {line}: unreachable code after return",
        detail={"line": line},
    )


def test_core_deletes_the_dead_statement():
    merged = "def f():\n    return 'hi'\n    return 'howdy'\n"
    repaired, deleted = whole_file_dead_code_repair(
        merged, [_failure(3)])
    assert repaired == "def f():\n    return 'hi'\n"
    assert deleted == 1


def test_core_deletes_multi_line_dead_statements_whole():
    merged = (
        "def f():\n"
        "    return 'hi'\n"
        "    x = other(\n"
        "        1, 2,\n"
        "    )\n"
    )
    repaired, deleted = whole_file_dead_code_repair(
        merged, [_failure(3)])
    assert repaired == "def f():\n    return 'hi'\n"
    assert deleted == 3  # one statement (3 lines) — deleted whole, not split


def test_core_requires_the_detector_to_clear():
    """The core recomputes the spans itself, so a partial repair is
    impossible — two stacked returns after a terminator are BOTH deleted
    and the detector clears."""
    merged = "def f():\n    return 'hi'\n    return 'mid'\n    return 'howdy'\n"
    repaired, _deleted = whole_file_dead_code_repair(
        merged, [_failure(3), _failure(4)])  # RR32-05: the sweep is
    # restricted to FLAGGED occurrences — in the real flow the validator
    # (RR30-45 occurrence counting) flags BOTH new dead lines, not just
    # the first; an unflagged stacked return is baseline and survives.
    assert "return 'mid'" not in repaired
    assert "return 'howdy'" not in repaired
    assert _py_unreachable_spans(repaired) == []


def test_core_declines_other_validators():
    merged = "def f():\n    return 'hi'\n    return 'howdy'\n"
    assert whole_file_dead_code_repair(
        merged, [_failure(3).__class__(validator="syntax", severity="error",
                                       message="broken")]) is None


def test_core_refuses_a_file_emptying_deletion(monkeypatch):
    """A span covering the whole file: the deletion would empty it — the
    refusal branch (defensive; real spans only cover function bodies)."""
    merged = "def f():\n    return 1\n"
    monkeypatch.setattr(
        "capybase.verification._py_unreachable_spans",
        lambda source: [("f", "return", 1, 2)])
    failures = [_failure(1)]
    assert whole_file_dead_code_repair(merged, failures) is None


# ---------------------------------------------------------------------------
# The whole-file repair beam rung
# ---------------------------------------------------------------------------


def _whole_file_unit(resolved: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=0, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=resolved, marker_span=None,
    )


def test_beam_rung_lands_the_dead_code_repair():
    from capybase.orchestrator import _try_deterministic_dead_code_repair

    merged = "def greet():\n    return 'hi'\n    return 'howdy'\n"
    unit = _whole_file_unit(merged)
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=merged)
    accepted = [(unit, cand)]
    failures = [_failure(3)]

    out = _try_deterministic_dead_code_repair(failures, accepted, 0)
    assert out is not None
    _unit_new, cand_new = out[0]
    assert cand_new.provenance == "deterministic_dead_code_repair"
    assert cand_new.resolved_text == "def greet():\n    return 'hi'\n"
    # the original accepted pair is untouched (immutability contract)
    assert accepted[0][1].resolved_text == merged


def test_beam_rung_declines_non_dead_code_shapes():
    from capybase.orchestrator import _try_deterministic_dead_code_repair

    merged = "def greet():\n    return 'hi'\n"
    unit = _whole_file_unit(merged)
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=merged)
    out = _try_deterministic_dead_code_repair(
        [_failure(3)], [(unit, cand)], 0)
    assert out is None  # no unreachable_code failure → defer to the LLM path


def test_beam_rung_fault_idx_bounds():
    from capybase.orchestrator import _try_deterministic_dead_code_repair

    unit = _whole_file_unit("def greet():\n    return 'hi'\n")
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text="def greet():\n    return 'hi'\n")
    # fault_idx beyond the accepted list → None (the beam's own guard)
    assert _try_deterministic_dead_code_repair(
        [_failure(3)], [(unit, cand)], 5) is None


def test_rr15_37_compound_statement_bodies_are_checked():
    """RR15-37 (CRITICAL): _descend walked compound bodies per-STATEMENT
    (_descend(item)) instead of passing the sequence to _check_body, so
    ``terminated`` was never set inside a branch — unreachable code
    after return/raise/break/continue in if/while/for/try/except/
    finally/with/else bodies was 100% invisible (all probes returned
    [] pre-fix). The sequence is the unit: _check_body(val, owner)."""
    from capybase.verification import _py_unreachable_spans

    assert _py_unreachable_spans(
        "def f():\n    if True:\n        return 1\n        print(2)\n"
    ) == [("f", "return", 4, 4)]
    assert _py_unreachable_spans(
        "def f():\n    while True:\n        continue\n        log(1)\n"
    ) == [("f", "continue", 4, 4)]
    assert _py_unreachable_spans(
        "def f():\n    with open('x') as g:\n        return\n        log(1)\n"
    ) == [("f", "return", 4, 4)]
    # else and finally bodies are sequences too
    assert _py_unreachable_spans(
        "def f(xs):\n    for x in xs:\n        break\n        print(2)\n"
        "    else:\n        return\n        print(3)\n"
    ) == [("f", "break", 4, 4), ("f", "return", 7, 7)]
    assert _py_unreachable_spans(
        "def f():\n    try:\n        pass\n    finally:\n"
        "        return 1\n        log(1)\n"
    ) == [("f", "return", 6, 6)]


def test_rr15_37_try_handlers_are_checked():
    """The except leg: the old attr loop carried "handlers" but dropped
    every item — ExceptHandler is not an ast.stmt, so the isinstance
    filter ate it (doubly dead with the dangling elif). Handler bodies
    are now checked like any other sequence."""
    from capybase.verification import _py_unreachable_spans

    spans = _py_unreachable_spans(
        "def f():\n    try:\n        return 1\n        print(2)\n"
        "    except ValueError:\n        raise\n        print(3)\n"
    )
    assert spans == [("f", "return", 4, 4), ("f", "raise", 7, 7)]


def test_rr15_37_class_methods_are_analyzed():
    """RR15-37 leg 2: the module scan iterated tree.body for FunctionDef
    only — ClassDef was never entered, so EVERY class method was
    unanalyzed ([] pre-fix, probe). Methods now report their own owner
    name, nested classes included."""
    from capybase.verification import _py_unreachable_spans

    assert _py_unreachable_spans(
        "class C:\n    def m(self):\n        return 1\n        print(2)\n"
    ) == [("m", "return", 4, 4)]
    # class nested in class
    assert _py_unreachable_spans(
        "class Outer:\n    class Inner:\n"
        "        def m(self):\n            return 1\n            log(2)\n"
    ) == [("m", "return", 5, 5)]
    # class nested in a function (was reachable pre-fix via the old
    # per-item descent — frozen as a control)
    assert _py_unreachable_spans(
        "def f():\n    class C:\n"
        "        def m(self):\n            return 1\n            log(2)\n"
        "    return C\n"
    ) == [("m", "return", 5, 5)]


def test_rr15_37_function_level_and_clean_controls_unchanged():
    """Controls: the shapes that always worked still work, and clean/
    trivial code stays clean — the fix adds detection, never flags the
    terminator's own nested block (the docstring law)."""
    from capybase.verification import _py_unreachable_spans

    assert _py_unreachable_spans(
        "def f():\n    return 1\n    print(2)\n"
    ) == [("f", "return", 3, 3)]
    assert _py_unreachable_spans(
        "def f(c):\n    if c:\n        return 1\n    return 2\n") == []
    assert _py_unreachable_spans(
        "def f():\n    return 1\n    pass\n") == []
    # the terminator's own nested block is never flagged
    assert _py_unreachable_spans(
        "def f(c):\n    if c:\n        return f'{g()}'\n    return 3\n"
    ) == []


def test_beam_rung_repairs_dead_code_in_the_composed_buffer():
    """RR15-37 follow-up: the unreachable_code detector validates the
    SPLICED FILE, but the rung's unit-text leg repaired only the unit's
    own resolved_text — dead code in the SHARED CONTEXT beyond the unit
    (the original body's return one line below the model's own return)
    declined: an indented fragment doesn't parse alone, every phase-2
    rung deferred, and the side fallback swapped the whole file to one
    side — silently erasing replayed obligations without ever meeting
    the causal obligation guard (the p39b regression, live-probed). The
    composed-buffer leg repairs the spliced file and returns a
    whole-file unit (the preprocessor rung's contract)."""
    from capybase.orchestrator import _try_deterministic_dead_code_repair

    original = ("class DatabaseManager:\n"
                "<<<<<<< CURRENT\n"
                "    def CurrentDefaultDatabase(self):\n"
                "=======\n"
                "    def GetDefaultDatabase(self):\n"
                ">>>>>>> REPLAYED\n"
                "        return 'default'\n")
    unit = ConflictUnit(
        session_id="s", step_index=0, path="manager.py", language="python",
        conflict_type="UU", unit_id="manager.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE",
            text="    def CurrentDefaultDatabase(self):\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="    def GetDefaultDatabase(self):\n"),
        original_worktree_text=original, marker_span=(1, 5))
    frag = "    def dflt(self):\n        return 'x'"
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=frag)

    # the unit-text leg declines: the fragment doesn't parse alone
    assert _try_deterministic_dead_code_repair(
        [_failure(4)], [(unit, cand)], 0) is None

    # the composed leg repairs the spliced buffer
    out = _try_deterministic_dead_code_repair(
        [_failure(4)], [(unit, cand)], 0, original=original)
    assert out is not None
    wf_unit, wf_cand = out[0]
    assert wf_cand.provenance == "deterministic_dead_code_repair"
    assert wf_unit.unit_kind == "whole_file"
    assert wf_unit.marker_span is None
    assert "def dflt" in wf_cand.resolved_text       # the model's opinion kept
    assert "return 'default'" not in wf_cand.resolved_text  # the dead line gone
    assert "return 'x'" in wf_cand.resolved_text
    from capybase.verification import _py_unreachable_spans
    assert _py_unreachable_spans(wf_cand.resolved_text) == []

    # without the original text the composed leg cannot run (defer)
    assert _try_deterministic_dead_code_repair(
        [_failure(4)], [(unit, cand)], 0, original=None) is None


def test_review_match_case_bodies_are_checked():
    """Review pass over RR15-37: ast.Match has NO 'body' attr (subject +
    cases), so match/case bodies were the same doubly-dead shape the
    except handlers were — dead code after return/raise inside any case
    body was invisible ([] pre-fix, probe). Case bodies are sequences
    like any other compound body."""
    from capybase.verification import _py_unreachable_spans

    assert _py_unreachable_spans(
        "def f(x):\n    match x:\n        case 1:\n"
        "            return 1\n            print(2)\n    return 0\n"
    ) == [("f", "return", 5, 5)]
    assert _py_unreachable_spans(
        "def f(x):\n    match x:\n        case 1:\n"
        "            return 1\n        case 2:\n"
        "            raise ValueError\n            log(3)\n    return 0\n"
    ) == [("f", "raise", 7, 7)]
    # controls: clean match stays clean, the match subject is never flagged
    assert _py_unreachable_spans(
        "def f(x):\n    match x:\n        case 1:\n            return 1\n"
        "    return 0\n") == []
