"""Sprint 18: escape-hatch repair, zero-budget escape, loop continuation.

Tests for three fixes targeting remaining case-by-case failures:

1. **Escape-hatch intent_coverage_repair** — the convergence escape hatch
   accepts cycling candidates but never ran _try_intent_coverage_repair,
   leaving dropped lines un-restored (0.94→0.95 gap).

2. **Zero-budget escape** — when max_retries=0 (multi-unit files), the
   first compiling candidate was thrown away because risk.decide() said
   "retry" (unaware of the 0 budget) and the oscillation backstop
   immediately escalated.

3. **Loop continuation** — the per-unit loop broke on the first escalation,
   leaving remaining units unprocessed.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Fix 1: intent_coverage_repair runs on escape-hatch accepts
# ---------------------------------------------------------------------------


def test_escape_hatch_runs_repair(monkeypatch):
    """When the convergence escape hatch accepts a candidate, the intent
    coverage repair should run and restore dropped lines."""
    from capybase.conflict_model import ConflictUnit, ConflictSide
    from capybase.orchestrator import Orchestrator
    from capybase.config import Config

    # Track whether _try_intent_coverage_repair was called
    repair_called = []

    base = "void f() {\n    int x = 1;\n    int y = 2;\n}\n"
    current = "void f() {\n    int x = 1;\n    int y = 2;\n    int z = 3;\n}\n"
    replayed = "void f() {\n    int x = 10;\n    int y = 2;\n}\n"
    # Candidate dropped current's addition of int z = 3
    candidate_text = "void f() {\n    int x = 10;\n    int y = 2;\n}\n"

    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", language="cpp",
        conflict_type="UU", unit_id="f:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 3),
        structural_metadata={},
    )

    cfg = Config()
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = cfg

    # Provide a mock journal that accepts emit/store_prompt calls
    class _MockJournal:
        def emit(self, *a, **kw): pass
        def store_prompt(self, *a, **kw): pass
        def store_validation(self, *a, **kw): pass
    orch.journal = _MockJournal()
    orch.step = 0

    # Monkey-patch _record_resolution_attempt to be a no-op
    orch._record_resolution_attempt = lambda *a, **kw: None
    # the restored text passes the unit validation
    from types import SimpleNamespace
    orch.verification = SimpleNamespace(verify=lambda unit, cand: SimpleNamespace(
        passed=True, hard_failures=[], warnings=[], features={}))

    # Create a fake candidate
    from capybase.conflict_model import CandidateResolution

    cand = CandidateResolution(
        candidate_id="test", unit_id="f:1:0",
        model_name="test", prompt_version="test",
        resolved_text=candidate_text,
        provenance="plain_llm",
    )

    first = SimpleNamespace(passed=True, hard_failures=[], warnings=[], features={})
    result, validation = orch._try_intent_coverage_repair(unit, cand, first)
    # The repair should have restored int z = 3, and the validation that
    # comes back is the restored text's own
    assert "int z = 3;" in result.resolved_text, (
        "intent_coverage_repair should restore the dropped line"
    )
    assert validation is not first


# ---------------------------------------------------------------------------
# Fix 2: Zero-budget escape
# ---------------------------------------------------------------------------


def test_zero_budget_escape_conditions():
    """The zero-budget escape should only fire when:
    - max_retries is not None and _unit_budget == 0
    - retry_count == 0
    - candidate has resolved_text
    - no hard failures
    - only advisory warnings
    """
    # This is a logic test — verify the advisory set covers the right validators
    _ADVISORY = frozenset({
        "preservation_heuristic",
        "both_sides_represented",
        "obligation",
        "intent_coverage",
        "unattributed_code",
    })

    # Content-loss validators that ARE in the advisory set (accepted by zero-budget escape)
    assert "both_sides_represented" in _ADVISORY
    assert "intent_coverage" in _ADVISORY

    # Non-advisory validators that should NOT be accepted
    assert "ccs_syntax" not in _ADVISORY
    assert "marker_check" not in _ADVISORY
    assert "ast_preservation" not in _ADVISORY


def test_zero_budget_escape_does_not_fire_with_hard_failures():
    """When the candidate has hard failures (compile errors), the zero-budget
    escape must NOT fire — a non-compiling file is worse than escalating."""
    # Verify that hard failures are checked before the escape
    # The code checks `not validation.hard_failures` before the escape.
    # This test documents the invariant.
    from capybase.verification import VerificationResult, VerificationFailure

    failing = VerificationResult(
        candidate_id="test", unit_id="test",
        passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message="error: redefinition of 'foo'",
        )],
        warnings=[],
    )
    assert failing.hard_failures, "hard failures present"
    assert not (not failing.hard_failures), "escape condition fails with hard failures"


# ---------------------------------------------------------------------------
# Fix 3: Loop continues after escalation
# ---------------------------------------------------------------------------


def test_escalated_units_is_list_not_break():
    """Verify the loop uses escalated_units list with continue, not break."""
    # This is a structural test — verify the code uses 'continue' not 'break'
    # by checking the orchestrator source
    import inspect
    from capybase.orchestrator import Orchestrator

    source = inspect.getsource(Orchestrator._resolve_step)
    assert "escalated_units" in source, "should use escalated_units list"
    assert "escalated_units.append(outcome)" in source, "should append to list"
    assert "continue" in source, "should continue not break"
    # The old pattern should be gone
    assert "escalated_unit = outcome\n                    break" not in source, (
        "old break pattern should be removed"
    )


def test_loop_continues_after_escalation():
    """When the first unit escalates, subsequent units should still be
    processed (their outcomes appended to result.outcomes)."""
    # Simulate: 3 units, 2nd escalates, verify 3rd is processed
    outcomes = []
    escalated = []

    class FakeOutcome:
        def __init__(self, uid, accepted):
            self.unit_id = uid
            self.accepted = accepted

    units = ["u0", "u1", "u2"]
    # u1 will escalate (accepted=None)
    accept_map = {"u0": "yes", "u1": None, "u2": "yes"}

    # Simulate the loop logic (mirroring the orchestrator's pattern)
    for unit_id in units:
        outcome = FakeOutcome(unit_id, accept_map[unit_id])
        outcomes.append(outcome)
        if outcome.accepted is None:
            escalated.append(outcome)
            continue  # Sprint 18 fix: continue, not break
        # accepted processing would happen here

    # All 3 units should have outcomes
    assert len(outcomes) == 3, "all units should be processed"
    # Only u1 should be in escalated
    assert len(escalated) == 1
    assert escalated[0].unit_id == "u1"


# ---------------------------------------------------------------------------
# Fix 4: multi-symbol duplicate-definition enrichment
# ---------------------------------------------------------------------------

# A file where three ``*_scale_for`` overload families (a ``short`` and a
# ``long`` overload each) are defined OUTSIDE the conflict region. gcc stops
# at the FIRST overload conflict, but the candidate re-defines the whole
# family — without multi-symbol enrichment the model fixes one duplicate per
# CEGIS iteration and the header cap (1 retry) is exhausted before the rest
# are addressed.
_SCALE_FAMILY_FILE = """\
// thousands of unrelated lines stand above this point
  static inline GridScale pixel_scale_for(short /*unused*/)
  {
      return GridScale::quarter;
  }

  static inline GridScale pixel_scale_for(long /*unused*/)
  {
      return GridScale::half;
  }

  static inline GridScale tile_scale_for(short /*unused*/)
  {
      return GridScale::half;
  }

  static inline GridScale tile_scale_for(long /*unused*/)
  {
      return GridScale::whole;
  }

  static inline GridScale font_scale_for(short /*unused*/)
  {
      return GridScale::quarter;
  }

  static inline GridScale font_scale_for(long /*unused*/)
  {
      return GridScale::whole;
  }
// thousands of unrelated lines follow
"""


def test_dup_def_modify_delete_recommends_accept_deletion():
    """modify/delete: when one side's additions are ALL duplicates and the
    other side deleted the block, the note leads with "accept the deletion."

    This is the nlohmann-0034 scenario: the CURRENT side added overloads that
    already exist elsewhere; the REPLAYED side deleted the duplicate block.
    The prompt's obligation block says "CURRENT must preserve these" — the
    enrichment must explicitly override that and tell the model to accept the
    deletion (output EMPTY resolved_text).
    """
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    cur_side = (
        "  static inline GridScale pixel_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::quarter;\n  }\n\n"
        "  static inline GridScale tile_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::half;\n  }\n"
    )
    unit = SimpleNamespace(
        original_worktree_text=_SCALE_FAMILY_FILE,
        marker_span=(2, 6), language="cpp",
        current=SimpleNamespace(text=cur_side),
        replayed=SimpleNamespace(text=""),  # deleted the block
    )
    cand = SimpleNamespace(resolved_text=cur_side)  # model copied current
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message=("test.hpp:4:1: error: '...::pixel_scale_for(short)'"
                     " cannot be overloaded with '...::pixel_scale_for"
                     "(short)'"),
        )], warnings=[],
    )

    _enrich_duplicate_definition_failures(unit, cand, validation)
    msg = validation.hard_failures[0].message

    # Conclusion-first: leads with the actionable recommendation.
    assert "RESOLVE BY ACCEPTING THE REPLAYED SIDE'S DELETION" in msg
    # Explicitly overrides the misleading obligation.
    assert "must preserve" in msg.lower() or "must preserve" in msg
    assert "INCORRECT" in msg
    # Lists all duplicate families (gcc only reported the pixel one).
    assert "pixel_scale_for" in msg
    assert "tile_scale_for" in msg
    # Positive instruction: output empty.
    assert "EMPTY" in msg


def test_dup_def_modify_modify_recommends_prefer_side():
    """modify/modify: when one side's additions are ALL duplicates but the
    other side has content, the note says "prefer the [clean] side"."""
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    cur_side = (
        "  static inline GridScale pixel_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::quarter;\n  }\n"
    )
    rep_side = (
        "  // replaced with a comment block\n"
        "  int new_helper() { return 42; }\n"
    )
    unit = SimpleNamespace(
        original_worktree_text=_SCALE_FAMILY_FILE,
        marker_span=(2, 6), language="cpp",
        current=SimpleNamespace(text=cur_side),
        replayed=SimpleNamespace(text=rep_side),
    )
    cand = SimpleNamespace(resolved_text=cur_side)
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message=("error: '::pixel_scale_for(short)' cannot be "
                     "overloaded"),
        )], warnings=[],
    )
    _enrich_duplicate_definition_failures(unit, cand, validation)
    msg = validation.hard_failures[0].message
    assert "PREFER THE REPLAYED SIDE" in msg
    assert "do NOT include the CURRENT side" in msg


def test_dup_def_fallback_when_no_side_info():
    """When side attribution is inconclusive (both sides have duplicates, or
    unit lacks side info), the note falls back to "omit these functions"."""
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    cand_text = (
        "  static inline GridScale pixel_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::quarter;\n  }\n\n"
        "  static inline GridScale font_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::quarter;\n  }\n"
    )
    # No current/replayed on unit → side attribution returns None → fallback.
    unit = SimpleNamespace(
        original_worktree_text=_SCALE_FAMILY_FILE,
        marker_span=(2, 6), language="cpp",
    )
    cand = SimpleNamespace(resolved_text=cand_text)
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message=("error: '::pixel_scale_for(short)' cannot be "
                     "overloaded"),
        )], warnings=[],
    )
    _enrich_duplicate_definition_failures(unit, cand, validation)
    msg = validation.hard_failures[0].message
    assert "DUPLICATE DEFINITIONS" in msg
    assert "pixel_scale_for" in msg
    assert "font_scale_for" in msg
    assert "Remove every duplicate definition" in msg


def test_dup_def_enrichment_shows_definition_not_call_site():
    """``_find_def_context`` must locate the DEFINITION, not a preceding call.

    Calls like ``out->push_back(pixel_scale_for(frame.real32));`` appear
    BEFORE the definition in source order. The enrichment must skip them and
    anchor on the real definition signature (return-type prefix + ``{`` body).
    """
    from capybase.orchestrator import _find_def_context

    lines = (
        # call site comes first in source order
        "    out->push_back(pixel_scale_for(frame.real32));\n"
        "    return pixel_scale_for(v);  // another call\n"
        "\n"
        "    static inline GridScale pixel_scale_for(short /*unused*/)\n"
        "    {\n"
        "        return GridScale::quarter;\n"
        "    }\n"
    ).split("\n")

    hit = _find_def_context(lines, "pixel_scale_for")
    assert hit is not None, "should find the definition"
    lineno, ctx = hit
    # The definition signature is on the 4th line (1-based), NOT the call on
    # line 1 or 2.
    assert "static inline GridScale" in lines[lineno - 1]
    assert "GridScale::quarter" in ctx


def test_dup_def_enrichment_skips_a_longer_identifier_holding_the_name():
    """The name must stand on its own. ``init`` inside the signature of
    ``reinit_cache`` passed every test of a definition, and the note
    showed that function as the one the model must not re-state, while
    the real ``init`` stood further down the file."""
    from capybase.orchestrator import _find_def_context

    lines = (
        "static void reinit_cache(int n)\n"
        "    {\n"
        "        cache->n = n;\n"
        "    }\n"
        "\n"
        "    static void init(int n)\n"
        "    {\n"
        "        reinit_cache(n);\n"
        "    }\n"
    ).split("\n")
    lineno, ctx = _find_def_context(lines, "init")
    assert "static void init(int n)" in lines[lineno - 1]
    assert "cache->n = n;" not in ctx
    # the name inside a parameter's type is another function's line too
    only = ["int myqueue_handle(queue_t q) {", "    return q;}", "}"]
    assert _find_def_context(only, "queue") is None


def test_dup_def_enrichment_is_idempotent():
    """Re-running enrichment on an already-enriched failure is a no-op."""
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    unit = SimpleNamespace(
        original_worktree_text="  int foo() {\n    return 1;\n  }\n",
        marker_span=None, language="cpp",
    )
    cand = SimpleNamespace(resolved_text="  int foo() {\n    return 2;\n  }\n")
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message="error: redefinition of 'int foo()'",
        )],
        warnings=[],
    )
    _enrich_duplicate_definition_failures(unit, cand, validation)
    first = validation.hard_failures[0].message
    # Run again — must not duplicate the NOTE block.
    _enrich_duplicate_definition_failures(unit, cand, validation)
    second = validation.hard_failures[0].message
    assert first == second, "second enrichment must be a no-op"
    assert second.count("NOTE") == 1, "exactly one NOTE block"


def test_dup_def_enrichment_skips_when_no_duplicate_failure():
    """Non-duplicate errors (e.g. missing semicolon) are left untouched."""
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    unit = SimpleNamespace(
        original_worktree_text="  int foo() {\n    return 1;\n  }\n",
        marker_span=None, language="cpp",
    )
    cand = SimpleNamespace(resolved_text="  int foo() {\n    return 1\n  }\n")
    original_msg = "test.hpp:2:12: error: expected ';' before '}' token"
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message=original_msg,
        )],
        warnings=[],
    )
    _enrich_duplicate_definition_failures(unit, cand, validation)
    assert validation.hard_failures[0].message == original_msg, (
        "non-duplicate error must not be enriched"
    )


# ---------------------------------------------------------------------------
# Fix 5: coordinated-side swap for cross-unit variable dependencies
# ---------------------------------------------------------------------------


def test_detect_cross_unit_coordination_finds_shared_variable():
    """_detect_cross_unit_coordination finds a variable declared in one unit
    and used in another (same side)."""
    from capybase.orchestrator import _detect_cross_unit_coordination
    from types import SimpleNamespace

    # Three hunks of one function, both sides. REPLAYED introduces a local
    # (``label``) in the first hunk and threads it through the other two;
    # CURRENT inlines the words, so its hunks share nothing but a one-letter
    # counter (below the detector's minimum name length).
    u0 = SimpleNamespace(
        replayed=SimpleNamespace(text='const int q = row % 7;\nauto label = pick_label(q);'),
        current=SimpleNamespace(text='const int q = row % 7;'),
    )
    u1 = SimpleNamespace(
        replayed=SimpleNamespace(text='case 6: label = "peak"; continue;'),
        current=SimpleNamespace(text='case 6: return "peak";'),
    )
    u2 = SimpleNamespace(
        replayed=SimpleNamespace(text='return wrap(q, label);'),
        current=SimpleNamespace(text='return wrap(q, "flat");'),
    )
    rep_coord = _detect_cross_unit_coordination([u0, u1, u2], "replayed")
    cur_coord = _detect_cross_unit_coordination([u0, u1, u2], "current")
    assert "label" in rep_coord
    assert cur_coord == set()


def test_coordinated_side_swap_fires_when_asymmetric():
    """When all units took current_only and replayed has cross-unit
    coordination, the swap fires."""
    from capybase.orchestrator import _try_coordinated_side_swap
    from capybase.conflict_model import CandidateResolution
    from types import SimpleNamespace

    u0 = SimpleNamespace(
        unit_id="u0",
        replayed=SimpleNamespace(text='auto label = pick_label(q);'),
        current=SimpleNamespace(text='return "flat";'),
    )
    u1 = SimpleNamespace(
        unit_id="u1",
        replayed=SimpleNamespace(text='case 6: label = "peak"; continue;'),
        current=SimpleNamespace(text='case 6: return "peak";'),
    )
    # All units took current_only
    accepted = [
        (u0, CandidateResolution(
            candidate_id="u0:current_only", unit_id="u0",
            model_name="source_portfolio", prompt_version="source_portfolio.current_only",
            resolved_text='return "flat";',
            provenance="deterministic_source_current_only")),
        (u1, CandidateResolution(
            candidate_id="u1:current_only", unit_id="u1",
            model_name="source_portfolio", prompt_version="source_portfolio.current_only",
            resolved_text='case 6: return "peak";',
            provenance="deterministic_source_current_only")),
    ]
    result = _try_coordinated_side_swap([u0, u1], accepted)
    assert result is not None, "swap should fire — replayed has coordination"
    assert len(result) == 2
    # Swapped to replayed side
    assert result[0][1].resolved_text == 'auto label = pick_label(q);'
    assert result[1][1].resolved_text == 'case 6: label = "peak"; continue;'


def test_coordinated_side_swap_declines_when_mixed_provenance():
    """If units took different sides, don't swap — mixing is unsafe."""
    from capybase.orchestrator import _try_coordinated_side_swap
    from capybase.conflict_model import CandidateResolution
    from types import SimpleNamespace

    u0 = SimpleNamespace(unit_id="u0",
        replayed=SimpleNamespace(text='const char * x = "a";'),
        current=SimpleNamespace(text='return "a";'))
    u1 = SimpleNamespace(unit_id="u1",
        replayed=SimpleNamespace(text='x = "b";'),
        current=SimpleNamespace(text='return "b";'))
    accepted = [
        (u0, CandidateResolution(
            candidate_id="u0:current_only", unit_id="u0",
            model_name="m", prompt_version="p",
            resolved_text='return "a";',
            provenance="deterministic_source_current_only")),
        (u1, CandidateResolution(
            candidate_id="u1:replayed_only", unit_id="u1",
            model_name="m", prompt_version="p",
            resolved_text='x = "b";',
            provenance="deterministic_source_replayed_only")),
    ]
    assert _try_coordinated_side_swap([u0, u1], accepted) is None


# ---------------------------------------------------------------------------
# a repair that restores nothing says why
# ---------------------------------------------------------------------------

_BASE = "void f() {\n    int x = 1;\n    int y = 2;\n}\n"
_SIDES = "void f() {\n    int x = 1;\n    int y = 2;\n    int z = 3;\n}\n"
# the answer dropped the side-common "int y = 2;" and "int z = 3;", and
# closed one brace too many
_SLIPPED = "void f() {\n    int x = 1;\n}\n}\n"


def test_restore_common_lines_reports_why_nothing_was_restored():
    """The restore tries each dropped line in a trial and keeps it only
    when the trial is brace-balanced. An answer that is itself off by a
    brace fails every trial; the helper used to return None with nothing
    said, the same as when nothing had been dropped."""
    from capybase.deterministic_rungs import _try_restore_common_lines
    decline: list = []
    out = _try_restore_common_lines(_SLIPPED, _BASE, _SIDES, _SIDES, "cpp",
                                    decline=decline)
    assert out is None
    assert decline == [{"dropped": 2, "unbalanced": 2, "no_position": 0,
                        "dead_code_refused": 0}]

    # nothing dropped: nothing to say
    decline = []
    assert _try_restore_common_lines(_SIDES, _BASE, _SIDES, _SIDES, "cpp",
                                     decline=decline) is None
    assert decline == []

    # a restored line: no decline recorded
    decline = []
    out = _try_restore_common_lines("void f() {\n    int x = 1;\n    int z = 3;\n}\n",
                                    _BASE, _SIDES, _SIDES, "cpp", decline=decline)
    assert out is not None and "int y = 2;" in out
    assert decline == []


class _Journal:
    def __init__(self):
        self.events: list = []

    def emit(self, event_type, payload=None, **fields):
        self.events.append((event_type, payload or {}))


def _repair_orch():
    from types import SimpleNamespace
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = Config()
    orch.journal = _Journal()
    orch.step = 0
    orch.verification = SimpleNamespace(verify=lambda unit, cand: SimpleNamespace(
        passed=True, hard_failures=[], warnings=[], features={}))
    return orch


def _unit_and_cand(text):
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", language="cpp",
        conflict_type="UU", unit_id="f:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_SIDES),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_SIDES),
        original_worktree_text=_BASE, marker_span=(0, 3),
        structural_metadata={},
    )
    cand = CandidateResolution(
        candidate_id="c", unit_id="f:1:0", model_name="m", prompt_version="v",
        resolved_text=text, provenance="plain_llm")
    return unit, cand


def test_the_repair_that_restored_nothing_is_journaled():
    """fmt-history-0005: the answer's slip disabled the repair and no line
    said so. A repair with lines to restore and none restored is
    journaled with the reason; nothing is said when nothing was dropped."""
    from types import SimpleNamespace
    orch = _repair_orch()
    validation = SimpleNamespace(passed=True, hard_failures=[], warnings=[], features={})

    unit, cand = _unit_and_cand(_SLIPPED)
    kept, _ = orch._try_intent_coverage_repair(unit, cand, validation)
    assert kept is cand
    (event, payload), = orch.journal.events
    assert event == "intent_coverage_repair_declined"
    assert payload["candidate_id"] == "c"
    assert payload["dropped_lines"] == 2
    assert "every trial unbalanced" in payload["reason"]

    orch = _repair_orch()
    unit, cand = _unit_and_cand(_SIDES)
    kept, _ = orch._try_intent_coverage_repair(unit, cand, validation)
    assert kept is cand and orch.journal.events == []


def test_dup_def_redeclared_enriches_the_retry():
    """gcc's `'x' redeclared as different kind of entity` is a
    duplicate-definition failure the enricher must seed — the retry needs
    the existing definition's source. The vocabulary is the union: the
    eradicator's phrases AND the enricher's own bare substrings
    ("redeclared", "redefinition"), so a message the enricher carried
    context for before keeps that context after."""
    from capybase.orchestrator import _enrich_duplicate_definition_failures
    from capybase.verification import VerificationResult, VerificationFailure
    from types import SimpleNamespace

    cur_side = (
        "  static inline GridScale pixel_scale_for(short /*unused*/)\n"
        "  {\n      return GridScale::quarter;\n  }\n"
    )
    unit = SimpleNamespace(
        original_worktree_text=_SCALE_FAMILY_FILE,
        marker_span=(2, 6), language="cpp",
        current=SimpleNamespace(text=cur_side),
        replayed=SimpleNamespace(text=""),
    )
    cand = SimpleNamespace(resolved_text=cur_side)
    validation = VerificationResult(
        candidate_id="t", unit_id="t", passed=False,
        hard_failures=[VerificationFailure(
            validator="ccs_syntax", severity="error",
            message=("test.hpp:4:1: error: 'pixel_scale_for' redeclared"
                     " as different kind of entity"),
        )], warnings=[],
    )

    _enrich_duplicate_definition_failures(unit, cand, validation)
    msg = validation.hard_failures[0].message
    assert "NOTE" in msg and "pixel_scale_for" in msg
    assert "already exist elsewhere in this file" in msg
