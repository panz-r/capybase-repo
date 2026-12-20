from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.verification import ValidationConfig, VerificationEngine


def _unit(base, current, replayed, worktree, span=(1, 5)):
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=worktree, marker_span=span,
    )


def _candidate(resolved, needs_human=False):
    return CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m", prompt_version="resolve_text_block.v2",
        resolved_text=resolved, needs_human=needs_human,
    )


def _engine():
    return VerificationEngine.default(ValidationConfig())


def test_passes_clean_resolution():
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    return 1 + 2")
    res = _engine().verify(unit, cand)
    assert res.passed, res.hard_failures
    assert not res.features["markers_remaining"]


def test_fails_on_remaining_markers():
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    x\n<<<<<<< still here\n")
    res = _engine().verify(unit, cand)
    assert not res.passed


def test_fails_on_empty_resolution():
    """An empty resolved_text is never a correct merge — hard-fail + retry.

    Without this guard, an empty candidate passes every other validator (no
    markers, splices to nothing, no entities to drop) and produces a corrupted
    splice that deletes the conflict region. Live-eval evidence: rust_impl :1:1
    accepted an empty candidate, corrupting the whole-file splice.
    """
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("")
    res = _engine().verify(unit, cand)
    assert not res.passed
    assert any(f.validator == "non_empty_resolution" for f in res.hard_failures)


def test_fails_on_whitespace_only_resolution():
    """Whitespace-only resolved_text is also rejected (not just truly empty)."""
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("   \n  \n")
    res = _engine().verify(unit, cand)
    assert not res.passed
    assert any(f.validator == "non_empty_resolution" for f in res.hard_failures)


def test_non_empty_resolution_passes_valid_text():
    """A candidate with actual content passes the empty-resolution guard."""
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    return 1")
    res = _engine().verify(unit, cand)
    # Passes the empty check (may fail others, but not non_empty_resolution).
    assert not any(f.validator == "non_empty_resolution" for f in res.hard_failures)


def test_fails_on_needs_human():
    worktree = "x\n<<<<<<< H\na\n=======\nb\n>>>>>>> c\n"
    unit = _unit("x", "a", "b", worktree)
    cand = _candidate("merged", needs_human=True)
    res = _engine().verify(unit, cand)
    assert not res.passed
    assert any(f.validator == "needs_human" for f in res.hard_failures)


def test_flags_copying_one_side():
    worktree = "x\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\n"
    unit = _unit("x", "cur", "rep", worktree)
    # resolved == current side verbatim
    cand = _candidate("cur")
    res = _engine().verify(unit, cand)
    # warning-level, not hard failure
    assert any(w.validator == "preservation_heuristic" for w in res.warnings)


def test_preservation_heuristic_actionable_missing_lines_when_additive():
    """When BOTH sides changed from base and the model copies one side verbatim,
    the warning must carry the SPECIFIC missing executable lines (change
    accounting), not a generic 'you copied one side' message. A small model
    seeing only 'copies one side' re-proposes the same side and converges.
    Surfaced by the gemma-4-e4b Rust run: 50 convergence cases."""
    # base differs from both sides; replayed added a line current lacks.
    worktree = "b\n<<<<<<< H\ncur\n=======\nrepline\n>>>>>>> b\n"
    unit = _unit("base", "current", "replayed\nrepline", worktree)
    cand = _candidate("current")  # model copied current, dropped replayed's add
    res = _engine().verify(unit, cand)
    pres = [w for w in res.warnings if w.validator == "preservation_heuristic"]
    assert pres, "preservation_heuristic should fire (missing obligation)"
    assert pres[0].detail.get("missing_lines"), (
        "should carry the specific missing line(s)")
    assert "repline" in pres[0].detail["missing_lines"]


def test_preservation_heuristic_passes_when_no_missing_obligations():
    """When the model copies one side but the other side's executable changes
    are all already present (EQUIVALENT) or comment-only (DEFERRED), the copy
    is correct — the validator PASSES (no warning). This is the fix for
    false-positive convergence where copying one side IS the right resolution."""
    # both sides added the SAME line; model copied current → replayed's add
    # is already present → no missing obligation → PASS.
    worktree = "fn a() {}\n<<<<<<< H\nfn b() {}\n=======\nfn b() {}\n>>>>>>> b\n"
    unit = _unit("fn a() {}", "fn a() {}\nfn b() {}", "fn a() {}\nfn b() {}", worktree)
    cand = _candidate("fn a() {}\nfn b() {}")
    res = _engine().verify(unit, cand)
    # A passing preservation check produces NO warning (the check passed).
    pres = [w for w in res.warnings if w.validator == "preservation_heuristic"]
    assert not pres, "fully-accounted copy should not produce a warning"
    assert res.features.get("change_accounted") is True, (
        "features should confirm the copy was accounted for")


def test_preservation_heuristic_passes_when_one_sided():
    """When only ONE side changed from base (the other equals base), copying the
    changed side is correct — no missing obligations → PASS (no warning)."""
    worktree = "y\n<<<<<<< H\nchanged\n=======\ny\n>>>>>>> b\n"
    unit = _unit("y", "changed", "y", worktree)  # only current changed
    cand = _candidate("changed")
    res = _engine().verify(unit, cand)
    pres = [w for w in res.warnings if w.validator == "preservation_heuristic"]
    assert not pres, "one-sided copy should PASS (no warning)"


# ---------------------------------------------------------------------------
# Both-sides-represented
# ---------------------------------------------------------------------------


def test_flags_drop_replayed_but_tweaked():
    """The gap the copy heuristic catches via genuine-merge accounting: candidate
    tweaks current so it no longer matches verbatim, but still drops replayed's
    additions entirely. The extended change-accounting (Phase 7) now detects
    this as a dropped branch change in a genuine merge."""
    worktree = "x\n<<<<<<< H\ncur1\ncur2\n=======\nrep1\nrep2\n>>>>>>> b\n"
    unit = _unit("x", "cur1\ncur2", "rep1\nrep2", worktree)
    cand = _candidate("cur1\ncur2X")  # tweaked current, replayed additions dropped
    res = _engine().verify(unit, cand)
    # both_sides_represented flags it (token-set level)
    assert any(w.validator == "both_sides_represented" for w in res.warnings)
    # Phase 7: preservation_heuristic now also detects this via genuine-merge
    # change-accounting (detects the specific dropped lines rep1/rep2). The
    # result is an advisory warning (passed=True) that enriches the audit trail.
    preservation = [w for w in res.warnings if w.validator == "preservation_heuristic"]
    # The preservation validator may pass (advisory) but still produce the detail.
    # The both_sides_represented validator is the one that blocks.
    # (RR57-22: the exact repeat of the assert above is gone.)
    assert res.features["dropped_a_side"] is True
    assert res.features["dropped_replayed_additions"] is True
    assert res.features["dropped_current_additions"] is False


def test_both_sides_present_passes():
    worktree = "x\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\n"
    unit = _unit("x", "cur", "rep", worktree)
    cand = _candidate("cur\nrep")  # union — both sides represented
    res = _engine().verify(unit, cand)
    assert not any(w.validator == "both_sides_represented" for w in res.warnings)
    assert res.features["dropped_a_side"] is False


# ---------------------------------------------------------------------------
# Value-resolution conflicts: a one-sided merge of a divergent value is CORRECT
# (the base operation is preserved; only the value/expression is resolved). The
# both-sides-represented + preservation-heuristic validators must NOT flag it.
# ---------------------------------------------------------------------------


def _unit_with_value_resolution(base, current, replayed, worktree, vr_feature):
    """A unit whose conflict_features carry a value_resolution classification
    (as the real extractor populates it)."""
    unit = _unit(base, current, replayed, worktree)
    unit.structural_metadata["conflict_features"] = {"value_resolution": vr_feature}
    return unit


def test_value_resolution_return_one_sided_merge_passes():
    """The gemma case: return 'hi' vs return 'howdy' (base return 'hello'). A
    one-sided merge (pick current) is correct — the return statement is
    preserved, only the value was resolved. Neither validator flags it."""
    worktree = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n=======\n"
        "    return 'howdy'\n>>>>>>> b\n"
    )
    unit = _unit_with_value_resolution(
        "def greet():\n    return 'hello'\n", "    return 'hi'",
        "    return 'howdy'", worktree, vr_feature="return",
    )
    cand = _candidate("    return 'hi'")  # picks current — correct value resolution
    res = _engine().verify(unit, cand)
    assert not any(
        w.validator in ("both_sides_represented", "preservation_heuristic")
        for w in res.warnings
    ), [w.validator for w in res.warnings]
    # The value-resolution classification rides the feature spine (the validator
    # also sets a boolean flag; either signal confirms the fast path fired).
    assert res.features.get("value_resolution")


def test_value_resolution_assignment_one_sided_merge_passes():
    """a = 5 vs a = f(x) - 2 (base a = 1): both assign to `a`; picking one side's
    RHS is a correct resolution. The validators must not flag the dropped side."""
    worktree = "a = 1\n<<<<<<< H\na = 5\n=======\na = f(x) - 2\n>>>>>>> b\n"
    unit = _unit_with_value_resolution(
        "a = 1", "a = 5", "a = f(x) - 2", worktree, vr_feature="assignment:a",
    )
    cand = _candidate("a = 5")  # picks current's RHS
    res = _engine().verify(unit, cand)
    assert not any(
        w.validator in ("both_sides_represented", "preservation_heuristic")
        for w in res.warnings
    )


def test_value_resolution_absent_still_enforces_both_sides():
    """When value_resolution is NOT set (genuine distinct additions), the
    validators apply their existing token-set pressure unchanged."""
    worktree = "x\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\n"
    unit = _unit_with_value_resolution("x", "cur", "rep", worktree, vr_feature="")
    cand = _candidate("cur")  # drops replayed — should be flagged
    res = _engine().verify(unit, cand)
    assert any(w.validator == "both_sides_represented" for w in res.warnings)


def test_value_resolution_synthesized_merge_not_auto_accepted():
    """Phase 5.1 contract enforcement: the value-resolution carve-out must ONLY
    fire when the candidate is a genuine ONE-SIDED merge (verbatim copy of one
    side). A SYNTHESIZED resolution (neither side verbatim) that drops a side's
    content must still be flagged — even for a value-resolution conflict. The
    prior code suppressed the validators unconditionally on the feature flag,
    so a synthesized merge that dropped a side-effect call was silently accepted."""
    worktree = (
        "def f():\n<<<<<<< H\n    return compute(x)\n=======\n"
        "    return compute(y)\n>>>>>>> b\n"
    )
    unit = _unit_with_value_resolution(
        "def f():\n    return compute(z)\n",
        "    return compute(x)", "    return compute(y)",
        worktree, vr_feature="return",
    )
    # A SYNTHESIZED resolution that NEITHER side verbatim — drops both calls'
    # args. This must NOT be auto-accepted by the value-resolution carve-out.
    cand = _candidate("    return None")
    res = _engine().verify(unit, cand)
    # The preservation_heuristic must fire (the candidate isn't a one-sided copy).
    # It flags "resolved text differs from both sides" — a synthesized merge the
    # LLM/critic must judge, not auto-accept.
    warnings = [w.validator for w in res.warnings]
    assert "preservation_heuristic" in warnings or "both_sides_represented" in warnings, (
        f"value-resolution carve-out auto-accepted a synthesized merge: {warnings}"
    )


def test_pure_deletion_side_no_false_positive():
    """A side that only DELETED base content (no additions) imposes no
    requirement — representing "nothing new" is trivially satisfied."""
    worktree = "keep\ndrop\n<<<<<<< H\nkeep\n=======\nkeep\nextra\n>>>>>>> b\n"
    # current side deleted 'drop' (pure deletion, no additions); replayed added
    # 'extra'. A merge carrying 'extra' must pass — current had nothing to add.
    unit = _unit("keep\ndrop", "keep", "keep\nextra", worktree)
    cand = _candidate("keep\nextra")
    res = _engine().verify(unit, cand)
    assert not any(w.validator == "both_sides_represented" for w in res.warnings)
    assert res.features["dropped_a_side"] is False


def test_both_sides_deletion_only_passes():
    # Both sides only removed content (no additions on either) → no requirement.
    worktree = "a\nb\nc\n<<<<<<< H\na\nc\n=======\na\nc\n>>>>>>> b\n"
    unit = _unit("a\nb\nc", "a\nc", "a\nc", worktree)
    cand = _candidate("a\nc")
    res = _engine().verify(unit, cand)
    assert not any(w.validator == "both_sides_represented" for w in res.warnings)


def test_both_sides_represented_disabled_via_config():
    # With the gate off, the warning is suppressed (gated by _enabled_for).
    worktree = "x\n<<<<<<< H\ncur\n=======\nrep\n>>>>>>> b\n"
    unit = _unit("x", "cur", "rep", worktree)
    cand = _candidate("cur")  # drops replayed
    cfg = ValidationConfig(reject_if_drops_a_side=False)
    res = VerificationEngine.default(cfg).verify(unit, cand)
    assert not any(w.validator == "both_sides_represented" for w in res.warnings)



def test_exact_splice_scope_rejects_outside_edits():
    worktree = "l1\nl2\n<<<<<<< H\na\n=======\nb\n>>>>>>> b\nl5\nl6\n"
    unit = _unit("x", "a", "b", worktree, span=(2, 6))
    # A valid merged text keeps outside lines intact.
    cand = _candidate("merged")
    res = _engine().verify(unit, cand)
    assert res.passed


def test_syntax_check_python():
    # Syntax checking now lives in Phase B (verify_file), not per-unit, so it
    # runs against the fully-spliced file. Per-unit verify no longer sets
    # syntax_checked (that feature moved to verify_file).
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    return 3")
    # Per-unit result: valid, but syntax_checked is absent (Phase A).
    res = _engine().verify(unit, cand)
    assert res.passed
    assert "syntax_checked" not in res.features

    # Phase B: whole-file syntax on the spliced result.
    fres = _engine().verify_file(
        unit.path, unit.language, unit.original_worktree_text,
        [(unit.marker_span, cand.resolved_text)],
    )
    assert fres.features.get("syntax_checked") is True
    assert fres.passed, fres.hard_failures


def test_a_timed_out_py_compile_is_unknown_never_a_pass(monkeypatch):
    # The oracle that never finished must not look like one that passed.
    # On expiry _py_compile_run answers None and both Python views
    # mapped that to "no error": the file gate stamped syntax_checked
    # True with no failure for a check that did not run, and a repair
    # seat accepting on the boolean would take an edit on an oracle
    # that never ran. The rust face answers UNKNOWN for the same shape
    # (UNKNOWN is not pass); the Python face gives that answer now too.
    import capybase.verification as _V

    def _never_finishes(source):
        return None

    monkeypatch.setattr(_V, "_py_compile_run", _never_finishes)
    worktree = (
        "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2"
        "\n>>>>>>> b\n"
    )
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((1, 5), "    return 3")])
    assert fres.features.get("syntax_outcome") == "unknown"
    assert not any(f.validator == "syntax" for f in fres.hard_failures)
    assert fres.features.get("syntax_passed") is not True


def test_the_compile_probe_leaves_nothing_in_the_scratch_root(
        tmp_path, monkeypatch):
    """A source that compiles makes py_compile write its bytecode into a
    cache directory beside the file it read. The probe removed its temp
    file and stopped there, so every compiling probe left one cached file
    in the scratch root for good."""
    import capybase.verification as _V

    root = tmp_path / "scratch"
    root.mkdir()
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(root))
    proc = _V._py_compile_run("def f():\n    return 1\n")
    assert proc is not None and proc.returncode == 0
    assert list(root.iterdir()) == []
    # a source that does not compile: the same, and the diagnostic stands
    proc = _V._py_compile_run("def f(:\n")
    assert proc is not None and proc.returncode != 0
    assert "SyntaxError" in proc.stderr
    assert list(root.iterdir()) == []


def test_verify_file_clean_multi_unit():
    """A two-hunk Python file, both resolved: whole file compiles, no markers."""
    # Two functions each with a one-line conflict, separated by a blank line.
    worktree = (
        "def a():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
        "\n"
        "def c():\n<<<<<<< H\n    return 3\n=======\n    return 4\n>>>>>>> b\n"
    )
    # spans: block1 = (1,5), block2 = (8,12)
    fres = _engine().verify_file(
        "app.py", "python", worktree,
        [((1, 5), "    return 1 + 2"), ((8, 12), "    return 3 + 4")],
    )
    assert fres.passed, fres.hard_failures
    assert fres.features.get("syntax_checked") is True
    assert fres.features.get("syntax_passed") is True
    assert fres.features.get("whole_file_markers_remaining") == 0


def test_verify_file_catches_cross_unit_syntax_error():
    """The core Phase B win: two resolutions that are valid Python each, but
    produce invalid code when juxtaposed. Per-unit validation could never
    catch this because each only saw one block spliced into a file whose
    other block was still raw markers."""
    # Two adjacent ``return`` statements at module top level (no enclosing def)
    # are individually fine lines, but together are a SyntaxError.
    worktree = (
        "<<<<<<< H\nreturn 1\n=======\nreturn 2\n>>>>>>> b\n"
        "<<<<<<< H\nreturn 3\n=======\nreturn 4\n>>>>>>> b\n"
    )
    fres = _engine().verify_file(
        "app.py", "python", worktree,
        [((0, 4), "return 1"), ((5, 9), "return 3")],
    )
    assert not fres.passed
    assert any(f.validator == "syntax" for f in fres.hard_failures)


def test_verify_file_catches_leaked_markers():
    """A resolution that itself smuggles in markers is caught at file level."""
    worktree = "<<<<<<< H\na\n=======\nb\n>>>>>>> b\n"
    fres = _engine().verify_file(
        "app.py", "python", worktree,
        [((0, 4), "x\n<<<<<<< sneaky\n")],
    )
    assert not fres.passed
    assert any(f.validator == "whole_file_markers" for f in fres.hard_failures)


# ---------------------------------------------------------------------------
# Verifier-model critic: the LLM judge that checks a
# resolution preserves both sides' semantic intent.
# ---------------------------------------------------------------------------


class FakeCriticClient:
    """Records calls and returns a canned critic verdict."""

    def __init__(self, verdict_json: str | Exception):
        self._verdict = verdict_json
        self.calls = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append({"messages": messages, "model": model})
        if isinstance(self._verdict, Exception):
            raise self._verdict
        return _LLMResp(self._verdict)


class _LLMResp:
    def __init__(self, text):
        self.text = text
        self.raw = {}


def _verifier_engine(client, *, severity="warning"):
    # The critic guardrail (assertion/reflection/hard-suppress) is a layer ON TOP
    # of the raw verdict. These tests exercise the critic's verdict SHAPE in
    # isolation, so disable the guardrail phases — otherwise a genuine-drop
    # scenario gets suppressed by Phase 2's reassessment (the fake client returns
    # the verdict schema, not the reassessment schema, so evidence_snippet is null
    # → squash). The guardrail has its own dedicated test module.
    cfg = ValidationConfig(
        enable_verifier_model=True, verifier_severity=severity,
        enable_verifier_reflection=False,
        enable_verifier_guardrail=False,
    )
    return VerificationEngine.default(
        cfg, extra_validators=[VerifierModelValidator(client, model_name="critic-m")]
    )


def test_verifier_inert_when_disabled_makes_no_call(verifier_critic_enabled):
    """enable_verifier_model off → the validator is inert AND makes no LLM call.
    This is the zero-cost default: existing deployments are untouched."""
    client = FakeCriticClient('{"preserves_current": false}')  # would fail if called
    cfg = ValidationConfig(enable_verifier_model=False)
    engine = VerificationEngine.default(
        cfg, extra_validators=[VerifierModelValidator(client, model_name="m")]
    )
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 1 + 2"))
    assert res.passed
    assert res.features["verifier_checked"] is False
    assert client.calls == []  # never called


def test_verifier_passes_when_preserves_both(verifier_critic_enabled):
    client = FakeCriticClient(
        '{"preserves_current": true, "preserves_replayed": true, "reason": "ok", "confidence": 0.9}'
    )
    engine = _verifier_engine(client)
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 1 + 2"))
    assert res.passed
    assert res.features["verifier_checked"] is True
    assert res.features["verifier_preserves_current"] is True
    assert res.features["verifier_preserves_replayed"] is True
    assert res.features["verifier_confidence"] == 0.9
    assert len(client.calls) == 1


def test_verifier_flags_dropped_side_as_warning_by_default(verifier_critic_enabled):
    """A resolution that drops the replayed side's intent → critic fails at the
    configured (warning) severity, surfacing as a warning, not a hard failure."""
    client = FakeCriticClient(
        '{"preserves_current": true, "preserves_replayed": false, '
        '"reason": "dropped replayed guard", "confidence": 0.8}'
    )
    engine = _verifier_engine(client, severity="warning")
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 1"))  # drops replayed side
    # Warning severity: validator disagrees but result still "passed" (no hard
    # failure), the disagreement surfaces as a warning.
    assert any(w.validator == "verifier_model" for w in res.warnings)
    assert res.features["verifier_preserves_replayed"] is False
    # default severity is warning → not a hard failure
    assert not any(f.validator == "verifier_model" for f in res.hard_failures)


def test_verifier_value_resolution_overrides_dropped_side(verifier_critic_enabled):
    """A one-sided value merge (return 'hi' picked over 'howdy') where the critic
    flags the dropped replayed side is OVERRIDDEN to a pass: for a value
    resolution, picking either side's value is correct (the base operation is
    preserved). The critic doesn't fight a correct value resolution."""
    client = FakeCriticClient(
        '{"preserves_current": true, "preserves_replayed": false, '
        '"reason": "replayed value dropped", "confidence": 0.9}'
    )
    engine = _verifier_engine(client, severity="warning")
    worktree = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n=======\n"
        "    return 'howdy'\n>>>>>>> b\n"
    )
    unit = _unit(
        "def greet():\n    return 'hello'\n", "    return 'hi'",
        "    return 'howdy'", worktree,
    )
    unit.structural_metadata["conflict_features"] = {"value_resolution": "return"}
    res = engine.verify(unit, _candidate("    return 'hi'"))  # picks current
    # The override relaxes the dropped-side verdict to a pass — no warning.
    assert not any(w.validator == "verifier_model" for w in res.warnings)
    assert res.features["verifier_checked"] is True


def test_verifier_hard_rejects_when_severity_error(verifier_critic_enabled):
    """Strict deployments (verifier_severity='error') treat a dropped-intent
    verdict as a hard failure that blocks acceptance."""
    client = FakeCriticClient(
        '{"preserves_current": false, "preserves_replayed": true, '
        '"reason": "dropped current", "confidence": 0.7}'
    )
    engine = _verifier_engine(client, severity="error")
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 2"))  # drops current side
    assert not res.passed
    assert any(f.validator == "verifier_model" for f in res.hard_failures)


def test_verifier_degrades_gracefully_on_client_error(verifier_critic_enabled):
    """A flaky critic (client raises) must never crash resolution — it skips
    and reports verifier_checked=False, leaving the candidate accepted."""
    client = FakeCriticClient(RuntimeError("LLM request failed"))
    engine = _verifier_engine(client)
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 1 + 2"))
    assert res.passed
    assert res.features["verifier_checked"] is False


def test_verifier_degrades_gracefully_on_unparseable_response(verifier_critic_enabled):
    """A malformed critic verdict (no JSON) skips rather than rejecting."""
    client = FakeCriticClient("the merge looks fine to me, no JSON here")
    engine = _verifier_engine(client)
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    res = engine.verify(unit, _candidate("    return 1 + 2"))
    assert res.passed
    assert res.features["verifier_checked"] is False


# Import the validator class used by the helpers above.
from capybase.verification import VerifierModelValidator  # noqa: E402


def test_verifier_prompt_contains_all_sides_and_candidate():
    """The critic prompt must show all three sides and the candidate resolution
    so the judge has the full intent-preservation context."""
    from capybase.resolution_engine import build_verifier_prompt
    from capybase.context_builder import ResolveContextBuilder

    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    return 1 + 2")
    prompt = build_verifier_prompt(unit, cand, ResolveContextBuilder().build(unit))
    assert "CURRENT_UPSTREAM_SIDE" in prompt
    assert "REPLAYED_COMMIT_SIDE" in prompt
    assert "BASE" in prompt
    assert "return 1 + 2" in prompt  # the candidate
    assert "preserves_current" in prompt  # the JSON verdict contract
    assert "preserves_replayed" in prompt


def test_conflict_critic_prompt_uses_complementary_focus():
    """The PoLL jury's second critic (build_verifier_prompt_conflict) asks a
    DIFFERENT question than the preservation critic: semantic CONFLICT/
    CONTRADICTION, not intent drop. Same JSON schema so the existing verdict
    parsing is reused. The distinct focus is what broadens jury coverage."""
    from capybase.resolution_engine import (
        build_verifier_prompt,
        build_verifier_prompt_conflict,
    )
    from capybase.context_builder import ResolveContextBuilder

    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("    return 1 + 2")
    ctx = ResolveContextBuilder().build(unit)
    preservation = build_verifier_prompt(unit, cand, ctx)
    conflict = build_verifier_prompt_conflict(unit, cand, ctx)
    # Both carry the same sides + candidate + JSON schema.
    for p in (preservation, conflict):
        assert "CURRENT_UPSTREAM_SIDE" in p
        assert "REPLAYED_COMMIT_SIDE" in p
        assert "preserves_replayed" in p
    # The conflict critic is framed around CONTRADICTION, not preservation.
    assert "CONFLICT" in conflict or "contradict" in conflict.lower()
    # The two prompts are genuinely different (distinct focus).
    assert conflict != preservation


def test_verifier_jury_member_uses_custom_prompt_and_name(verifier_critic_enabled):
    """A VerifierModelValidator constructed with prompt_builder + name_suffix uses
    the custom prompt and a distinguishable name (verifier_model_<suffix>), so the
    jury's members are individually auditable and route via the prefix match."""
    from capybase.resolution_engine import build_verifier_prompt_conflict
    from capybase.verification import VerifierModelValidator, ValidationConfig, VerificationContext

    # A fake client that captures the prompt it's asked to judge with.
    class _Cap:
        def __init__(self):
            self.prompt = ""
        def complete(self, messages, **kw):
            self.prompt = messages[-1]["content"]
            return _LLMResp('{"preserves_current": true, "preserves_replayed": true, "reason": "ok", "confidence": 0.9}')

    cap = _Cap()
    critic = VerifierModelValidator(
        cap, model_name="m", prompt_builder=build_verifier_prompt_conflict,
        name_suffix="conflict",
    )
    assert critic.name == "verifier_model_conflict"
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    vctx = VerificationContext(unit=unit, candidate=_candidate("    return 1 + 2"),
                               config=ValidationConfig(enable_verifier_model=True))
    critic.verify(vctx)
    # The prompt used was the conflict-focus one.
    assert "CONFLICT" in cap.prompt or "contradict" in cap.prompt.lower()



# ---------------------------------------------------------------------------
# VeriGuard-style deterministic policy gate: the only check that
# inspects WHAT a patch introduces (imports/calls), not just its structure.
# ---------------------------------------------------------------------------


def _rule(name, kind, pattern, severity="error", reason=""):
    from capybase.config import PolicyRule

    return PolicyRule(name=name, kind=kind, pattern=pattern, severity=severity, reason=reason)


def _gate_engine(rules):
    """A VerificationEngine with the policy gate enabled and the given rules."""
    cfg = ValidationConfig(
        enable_policy_gate=True, policy_rules=tuple(rules),
        # The per-unit syntax validators false-fail on the fragmentary candidates
        # these tests use (they test the policy gate, not syntax); disable them.
        enable_per_unit_syntax_check=False,
    )
    return VerificationEngine.default(cfg)


def _py_unit():
    return _unit(
        "def f():\n    pass", "    return 1", "    return 2",
        "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n",
    )


def test_extract_policy_facts_imports_and_calls():
    """The ast extractor collects plain/dotted imports and plain/dotted calls."""
    from capybase.verification import _extract_policy_facts

    facts = _extract_policy_facts(
        "import os\n"
        "from subprocess import run, Popen\n"
        "import urllib.request\n"
        "\n"
        "def f():\n"
        "    eval('1')\n"
        "    os.system('ls')\n"
        "    subprocess.run(['x'])\n",
        "python",
    )
    assert "os" in facts.imports
    assert "subprocess" in facts.imports          # from-import module
    assert "urllib.request" in facts.imports       # dotted import
    assert "eval" in facts.calls
    assert "os.system" in facts.calls
    assert "subprocess.run" in facts.calls


def test_extract_policy_facts_empty_for_unparseable():
    """Unparseable text yields empty facts (no crash); the syntax validator
    catches the syntax error separately."""
    from capybase.verification import _extract_policy_facts

    facts = _extract_policy_facts("def f(:\n  broken", "python")
    assert facts.imports == set()
    assert facts.calls == set()


def test_extract_policy_facts_handles_splice_fragment():
    """The resolved_text is a splice FRAGMENT, not a whole module — it may
    contain a bare return or leading-indent that isn't valid at module scope.
    The extractor must still find the calls/imports inside it (wrapping in a
    dummy function body). This is the real production path: candidates carry
    fragments, and without this the gate would see every fragment as empty."""
    from capybase.verification import _extract_policy_facts

    # Bare return with an eval call — invalid as a module, valid as a fragment.
    facts = _extract_policy_facts("    return eval('1') + 'howdy'", "python")
    assert "eval" in facts.calls
    # Import inside a fragment still detected.
    facts2 = _extract_policy_facts("    import subprocess\n    x = 1", "python")
    assert "subprocess" in facts2.imports


def test_extract_policy_facts_empty_for_non_python():
    """The gate is Python-only; other languages yield empty facts (no-op)."""
    from capybase.verification import _extract_policy_facts

    facts = _extract_policy_facts("fn main() { let x = 1; }", "rust")
    assert facts.imports == set()
    assert facts.calls == set()


def test_policy_gate_inert_when_disabled():
    """enable_policy_gate off → the gate is a no-op: passed, policy_checked
    False, and risk_tags untouched. This is the zero-cost default."""
    cfg = ValidationConfig(enable_policy_gate=False, enable_per_unit_syntax_check=False)
    engine = VerificationEngine.default(
        cfg,
        extra_validators=[PolicyGateValidator()],
    )
    unit = _py_unit()
    res = engine.verify(unit, _candidate("import subprocess\nx = 1"))
    assert res.passed
    assert res.features["policy_checked"] is False
    assert unit.risk_tags == []  # not tagged


def test_policy_gate_inert_when_no_rules():
    """Enabled but no rules → still a no-op (the code ships no rules)."""
    cfg = ValidationConfig(
        enable_policy_gate=True, policy_rules=(), enable_per_unit_syntax_check=False,
    )
    engine = VerificationEngine.default(
        cfg,
        extra_validators=[PolicyGateValidator()],
    )
    res = engine.verify(_py_unit(), _candidate("import subprocess\nx = 1"))
    assert res.passed
    assert res.features["policy_checked"] is False


def test_policy_gate_flags_forbidden_import():
    """A patch that imports a forbidden module is flagged + tagged."""
    engine = _gate_engine([_rule("no_subprocess", "forbid_import", "subprocess")])
    unit = _py_unit()
    res = engine.verify(unit, _candidate("import subprocess\nsubprocess.run(['x'])\n"))
    assert not res.passed
    assert res.features["policy_checked"] is True
    assert res.features["policy_violation_count"] == 1
    assert res.features["policy_no_subprocess_violated"] is True
    assert "policy:no_subprocess" in unit.risk_tags


def test_policy_gate_prefix_matches_dotted_call():
    """A forbid_call rule with pattern "subprocess" catches subprocess.run —
    prefix matching is what makes a single rule cover a whole module's calls."""
    engine = _gate_engine([_rule("no_subprocess_call", "forbid_call", "subprocess")])
    res = engine.verify(_py_unit(), _candidate("import subprocess\nsubprocess.run(['x'])\n"))
    assert not res.passed
    assert res.features["policy_no_subprocess_call_violated"] is True


def test_policy_gate_flags_builtin_eval():
    engine = _gate_engine([_rule("no_eval", "forbid_call", "eval")])
    unit = _py_unit()
    res = engine.verify(unit, _candidate("x = eval('1+1')\n"))
    assert not res.passed
    assert "policy:no_eval" in unit.risk_tags


def test_policy_gate_clean_patch_passes():
    """A patch with no forbidden imports/calls passes; risk_tags stay empty."""
    engine = _gate_engine([
        _rule("no_subprocess", "forbid_import", "subprocess"),
        _rule("no_eval", "forbid_call", "eval"),
    ])
    unit = _py_unit()
    res = engine.verify(
        unit, _candidate("import json\nx = json.dumps({'a': 1})\n")
    )
    assert res.passed
    assert res.features["policy_checked"] is True
    assert res.features["policy_violation_count"] == 0
    assert unit.risk_tags == []


def test_policy_gate_warning_does_not_hard_fail():
    """A warning-severity rule flags the patch but does not hard-fail it: the
    result stays passed and the violation surfaces as a warning, where
    the risk engine and the report read it."""
    engine = _gate_engine([_rule("warn_subprocess", "forbid_import", "subprocess", severity="warning")])
    res = engine.verify(_py_unit(), _candidate("import subprocess\nx = 1\n"))
    assert res.passed  # warning → not a hard failure
    assert res.features["policy_violation_count"] == 1
    assert "policy_gate" in [w.validator for w in res.warnings]
    gate = [w for w in res.warnings if w.validator == "policy_gate"]
    assert "subprocess" in gate[0].message


def test_policy_gate_error_dominates_warning():
    """When one rule is error and another is warning, the max severity wins and
    the result hard-fails."""
    engine = _gate_engine([
        _rule("warn_eval", "forbid_call", "eval", severity="warning"),
        _rule("err_subprocess", "forbid_import", "subprocess", severity="error"),
    ])
    res = engine.verify(
        _py_unit(), _candidate("import subprocess\nx = eval('1')\n")
    )
    assert not res.passed  # error-severity violation present
    assert res.features["policy_violation_count"] == 2


# Import the validator used by the helpers above.
from capybase.verification import PolicyGateValidator  # noqa: E402


# ---------------------------------------------------------------------------
# LLM code-smell detection: a deterministic ast-based pre-test
# quality filter for smells common in LLM-generated code.
# ---------------------------------------------------------------------------


def _smell_engine(severity="warning"):
    cfg = ValidationConfig(
        enable_code_smell_checks=True, code_smell_severity=severity,
        enable_per_unit_syntax_check=False,  # fragmentary candidates; not testing syntax
    )
    return VerificationEngine.default(cfg)




def test_smell_detect_nan_comparison():
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells("import numpy as np\nx = (a == np.nan)\n", "python")
    names = [f.name for f in findings]
    assert "nan_comparison" in names


def test_smell_detect_nan_comparison_inequality():
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells("import numpy as np\nflag = a != np.nan\n", "python")
    assert any(f.name == "nan_comparison" for f in findings)


def test_smell_detect_chain_indexing():
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells("x = df['a']['b']\n", "python")
    assert any(f.name == "chain_indexing" for f in findings)


def test_the_chain_indexing_docstring_states_the_tuple_law():
    """The detector's docstring said ``.loc``/``.iloc`` are not flagged
    while the body flagged ``df.loc[0]['b']``: only the tuple subscript
    is exempt."""
    from capybase.verification import _SmellDetector, _detect_code_smells

    doc = " ".join((_SmellDetector.__doc__ or "").split())
    assert ("A tuple subscript (``df.loc[0, 'b']``) is not flagged; "
            "a chained one (``df.loc[0]['b']``) is.") in doc
    assert ".loc``/``.iloc`` are not flagged" not in doc

    def _names(src):
        return [f.name for f in _detect_code_smells(src, "python")]

    assert "chain_indexing" in _names("x = df.loc[0]['b']\n")
    assert "chain_indexing" not in _names("x = df.loc[0, 'b']\n")


def test_smell_detect_unseeded_randomness():
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells("import random\nx = random.random()\n", "python")
    assert any(f.name == "unseeded_randomness" for f in findings)


def test_smell_clean_code_no_findings():
    """Correct idioms are NOT flagged: np.isnan, .loc indexing, seeded random."""
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells(
        "import numpy as np\nimport random\n"
        "random.seed(42)\n"
        "flag = np.isnan(a)\n"   # correct idiom, not == np.nan
        "x = df.loc['a', 'b']\n",  # .loc, not chained [][]
        "python",
    )
    assert findings == []


def test_smell_seeded_random_not_flagged():
    """random calls WITH a seed present → no unseeded_randomness finding."""
    from capybase.verification import _detect_code_smells

    findings = _detect_code_smells(
        "import random\nrandom.seed(0)\nx = random.randint(1, 10)\n", "python"
    )
    assert not any(f.name == "unseeded_randomness" for f in findings)


def test_smell_empty_for_non_python():
    from capybase.verification import _detect_code_smells

    assert _detect_code_smells("let x = a == np.nan;", "rust") == []


def test_smell_empty_for_unparseable():
    from capybase.verification import _detect_code_smells

    assert _detect_code_smells("def f(:\n  broken", "python") == []


def test_smell_validator_inert_when_disabled():
    """enable_code_smell_checks off → inert: passed, smell_checked False,
    risk_tags untouched. The zero-cost default."""
    cfg = ValidationConfig(enable_code_smell_checks=False, enable_per_unit_syntax_check=False)
    engine = VerificationEngine.default(
        cfg, extra_validators=[CodeSmellValidator()]
    )
    unit = _py_unit()
    res = engine.verify(unit, _candidate("import numpy as np\nx = a == np.nan\n"))
    assert res.passed
    assert res.features["smell_checked"] is False
    assert unit.risk_tags == []


def test_smell_validator_flags_nan_comparison():
    """Gate on + a candidate with == np.nan → flagged + tagged."""
    engine = _smell_engine()
    unit = _py_unit()
    res = engine.verify(unit, _candidate("import numpy as np\nx = a == np.nan\n"))
    # Default severity is warning → not a hard failure, but flagged — and
    # the finding reaches the warnings list, as every advisory validator's
    # does.
    assert res.passed
    assert res.features["smell_checked"] is True
    assert res.features["smell_count"] == 1
    assert res.features["smell_nan_comparison"] is True
    assert "smell:nan_comparison" in unit.risk_tags
    assert "code_smell" in [w.validator for w in res.warnings]


def test_smell_validator_clean_patch_passes():
    """A clean candidate → passed, smell_checked True, empty tags."""
    engine = _smell_engine()
    unit = _py_unit()
    res = engine.verify(unit, _candidate("x = a + b\n"))
    assert res.passed
    assert res.features["smell_checked"] is True
    assert res.features["smell_count"] == 0
    assert unit.risk_tags == []


def test_smell_validator_error_severity_hard_fails():
    """code_smell_severity='error' → a smelly candidate is hard-blocked."""
    engine = _smell_engine(severity="error")
    res = engine.verify(_py_unit(), _candidate("x = df['a']['b']\n"))
    assert not res.passed
    assert res.features["smell_chain_indexing"] is True


def test_smell_validator_handles_fragment():
    """A bare-return splice fragment with a smell inside is still detected —
    reuses the policy gate's fragment-tolerant parser."""
    engine = _smell_engine()
    unit = _py_unit()
    res = engine.verify(unit, _candidate("    return a == np.nan\n"))
    assert res.features["smell_nan_comparison"] is True


from capybase.verification import CodeSmellValidator  # noqa: E402


# ---------------------------------------------------------------------------
# No-worse-than-before diagnostics (#7): compute_diagnostic_delta + the Python
# syntax delta + the unified introduced_diagnostics rollup.
# ---------------------------------------------------------------------------


def test_compute_diagnostic_delta_returns_only_new_messages():
    """The shared delta returns after-errors absent from baseline, deduplicated."""
    from capybase.verification import compute_diagnostic_delta
    baseline = ["missing sep", "old error"]
    after = ["missing sep", "old error", "NEW error", "NEW error"]
    assert compute_diagnostic_delta(baseline, after) == ["NEW error"]


def test_compute_diagnostic_delta_empty_when_nothing_new():
    from capybase.verification import compute_diagnostic_delta
    assert compute_diagnostic_delta(["a", "b"], ["a", "b"]) == []
    assert compute_diagnostic_delta([], []) == []


def test_compute_diagnostic_delta_drift_tolerant_codes_suppress_message_drift():
    """For drift-tolerant codes (E0432/E0433 — crate-path resolution errors whose
    message text drifts between a marker-blanked baseline and a spliced
    candidate), the delta keys on the CODE alone so a pre-existing E0432 in
    baseline suppresses an E0432 in the candidate even if the message text
    differs (Issue 3 from the live realworld eval)."""
    from capybase.adapters.lsp import Diagnostic
    from capybase.verification import compute_diagnostic_delta
    baseline = [
        Diagnostic(severity="error", code="E0432",
                   message="unresolved import: crate::foo"),
    ]
    after = [
        Diagnostic(severity="error", code="E0432",
                   message="unresolved import: crate::foo::bar"),  # drifted
        Diagnostic(severity="error", code="E0308", message="mismatched types"),  # genuinely new
    ]
    new = compute_diagnostic_delta(baseline, after)
    # The E0432 is suppressed (drift-tolerant code in baseline); the E0308 is new.
    assert len(new) == 1, f"expected 1 new error, got {new}"
    assert "mismatched types" in new[0]


def test_compute_diagnostic_delta_non_drift_codes_not_suppressed_by_code():
    """Regression guard: a non-drift-tolerant code (E0425 'cannot find value') is
    NOT suppressed by code-match alone — a candidate E0425 for a DIFFERENT symbol
    than the baseline's E0425 is genuinely new. (This was the regression that
    broke test_cargo_catches_introduced_error when code-keying was too broad.)"""
    from capybase.adapters.lsp import Diagnostic
    from capybase.verification import compute_diagnostic_delta
    baseline = [
        Diagnostic(severity="error", code="E0425",
                   message="cannot find value `marker_garbage`"),
    ]
    after = [
        Diagnostic(severity="error", code="E0425",
                   message="cannot find value `zzz`"),  # DIFFERENT symbol
    ]
    new = compute_diagnostic_delta(baseline, after)
    assert len(new) == 1, (
        f"E0425 for a different symbol must NOT be suppressed by code-match: {new}"
    )


def test_compute_diagnostic_delta_suppress_codes_drops_configured():
    """The configurable crate-path suppression set drops matching codes even
    when they're genuinely new (not in baseline) — for the standalone-rustc /
    no-full-crate context where E0432/E0433 are undecidable."""
    from capybase.adapters.lsp import Diagnostic
    from capybase.verification import compute_diagnostic_delta
    baseline = []  # no baseline errors
    after = [
        Diagnostic(severity="error", code="E0432", message="unresolved import"),
        Diagnostic(severity="error", code="E0433", message="could not find type"),
        Diagnostic(severity="error", code="E0308", message="mismatched types"),
    ]
    # With suppression of E0432/E0433, only the real error (E0308) survives.
    new = compute_diagnostic_delta(
        baseline, after, suppress_codes={"E0432", "E0433"})
    assert len(new) == 1, f"expected only E0308 to survive, got {new}"
    assert "mismatched types" in new[0]
    # Without suppression, all three are new (the default behavior).
    new_default = compute_diagnostic_delta(baseline, after)
    assert len(new_default) == 3


def test_py_compile_syntax_delta_catches_a_new_error():
    """A merge that introduces a syntax error the clean baseline didn't have is
    flagged with the new error count (not just a bare fail)."""
    # Baseline: valid. Candidate: an introduced unclosed paren.
    worktree = "<<<<<<< H\nx = 1\n=======\nx = 2\n>>>>>>> b\n"
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((0, 4), "x = (unclosed")]
    )
    assert not fres.passed
    assert any(f.validator == "syntax" for f in fres.hard_failures)
    assert fres.features["syntax_new_error_count"] >= 1


def test_py_compile_delta_strict_when_baseline_also_broken():
    """When the blanked baseline ALSO has a syntax error (e.g. a pre-existing
    bare return outside the conflict), the delta can't distinguish pre-existing
    from merge-introduced → strict floor applies (any candidate error fails).
    The conservative choice: the delta is trusted ONLY when the baseline
    compiles cleanly. A candidate sharing a pre-existing error is held to the
    strict floor (never silently accepted with a syntax error)."""
    worktree = "return 999\n<<<<<<< H\nx = 1\n=======\nx = 2\n>>>>>>> b\n"
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((1, 5), "x = 1")]
    )
    # Baseline has `return 999` → broken → strict floor → fails.
    assert not fres.passed


def test_py_compile_delta_falls_back_to_strict_when_baseline_broken():
    """When the blanked conflict ITSELF has a syntax error (the cross-unit
    juxtaposition case), the delta can't tell pre-existing from introduced →
    fall back to the strict floor (any candidate error fails). Regression guard
    for test_verify_file_catches_cross_unit_syntax_error."""
    worktree = (
        "<<<<<<< H\nreturn 1\n=======\nreturn 2\n>>>>>>> b\n"
        "<<<<<<< H\nreturn 3\n=======\nreturn 4\n>>>>>>> b\n"
    )
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((0, 4), "return 1"), ((5, 9), "return 3")]
    )
    assert not fres.passed  # baseline-broken → strict floor catches it


def test_introduced_diagnostics_rollup_is_summed():
    """The unified introduced_diagnostics feature sums the per-check new counts."""
    # A Python file with an introduced syntax error → syntax_new_error_count >= 1
    # → introduced_diagnostics >= 1.
    worktree = "<<<<<<< H\nx = 1\n=======\nx = 2\n>>>>>>> b\n"
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((0, 4), "x = (unclosed")]
    )
    assert (
        fres.features["introduced_diagnostics"]
        == int(fres.features.get("syntax_new_error_count", 0))
        + int(fres.features.get("lsp_new_error_count", 0))
        + int(fres.features.get("clippy_new_finding_count", 0))
    )
    assert fres.features["introduced_diagnostics"] >= 1


def test_introduced_diagnostics_zero_on_clean_merge():
    """A clean merge introduces no diagnostics."""
    worktree = "<<<<<<< H\na = 1\n=======\nb = 2\n>>>>>>> b\n"
    fres = _engine().verify_file(
        "app.py", "python", worktree, [((0, 4), "a = 1\nb = 2")]
    )
    assert fres.passed
    assert fres.features["introduced_diagnostics"] == 0


# ---------------------------------------------------------------------------
# Round 41 — verification validators: comment/string leak, stale AST span
# ---------------------------------------------------------------------------


def test_r41_both_sides_represented_no_comment_leak():
    """r41 (HIGH): ``BothSidesRepresentedValidator._token_set`` extracted
    identifiers from comments and string literals (it did ``re.findall(r'\\w+')``
    with no blanking). A side's distinctive addition that was DROPPED from the
    code but survived in a comment satisfied the 'represented' check → a false
    PASS (silent data loss). Now blanks comments/strings first, mirroring
    ``referenced_symbols``.

    Here current changes ``timeout = 0`` → ``timeout = 30``; the candidate
    REVERTS that edit but leaves ``30`` only in a trailing comment. The validator
    must flag it (the current side's value change is not represented in code)."""
    worktree = "<<<<<<< H\ntimeout = 30\n=======\ntimeout = 0\n>>>>>>> b\n"
    unit = _unit("timeout = 0", "timeout = 30", "timeout = 0", worktree, span=(0, 4))
    # Candidate reverts current's edit; '30' survives only in a comment.
    cand = _candidate("timeout = 0  # was 30")
    res = _engine().verify(unit, cand)
    # The current side's distinctive addition ('30') is NOT in the code — only
    # in a comment. The validator must flag it (warning or failure).
    assert res.features.get("dropped_a_side") is True or any(
        w.validator == "both_sides_represented" for w in res.warnings
    ), (
        f"comment leak → false PASS on a reverted value change: {res.features}"
    )


# ---------------------------------------------------------------------------
# RR-N-07: the comment blanking's language threading — the r41/r43 pins above
# covered only PYTHON (the one direction where the old language-omitted call
# was coincidentally correct). For every Family-A unit the old code blanked
# NEITHER // nor /* */ comments (dropped code named in a comment read as
# represented) and DID blank #include/#[derive] as comments (dropped
# directives unflaggable).
# ---------------------------------------------------------------------------


def test_rr_n07_no_comment_leak_family_a():
    """THE r41 shape in Rust: current's edit reverted, the value survives
    only in a ``//`` comment — under the old Family-B default blanking the
    comment was NOT blanked and the drop read as a PASS."""
    base = "let timeout: u32 = 0;"
    current = "let timeout: u32 = 30;"
    worktree = f"<<<<<<< H\n{current}\n=======\n{base}\n>>>>>>> b\n"
    unit = _unit_rust(base, current, base, worktree)
    cand = _candidate(f"{base}  // was 30")
    res = _engine().verify(unit, cand)
    assert res.features.get("dropped_a_side") is True or any(
        w.validator == "both_sides_represented" for w in res.warnings
    ), (
        f"// comment leak → false PASS on a reverted value change: {res.features}"
    )


def test_rr_n07_directives_visible_family_a():
    """A dropped ``#[derive(Debug)]`` must be flaggable: under the old
    Family-B default the ``#``-directive was blanked AS A COMMENT in all
    four token sets, so the side's additions came out empty and the drop
    was invisible."""
    base = "pub struct Config {\n    pub name: String,\n}"
    current = "#[derive(Debug)]\n" + base
    worktree = f"<<<<<<< H\n{current}\n=======\n{base}\n>>>>>>> b\n"
    unit = _unit_rust(base, current, base, worktree)
    cand = _candidate(base)  # the derive is dropped entirely
    res = _engine().verify(unit, cand)
    assert res.features.get("dropped_a_side") is True or any(
        w.validator == "both_sides_represented" for w in res.warnings
    ), (
        f"blanked #[derive] → dropped directive unflaggable: {res.features}"
    )


def test_rr_n07_python_hash_comments_still_blank():
    """The Family-B contract is UNCHANGED: a python unit's ``#`` comment
    still blanks (the explicit-language mirror of the r41 pin)."""
    base = "timeout = 0"
    current = "timeout = 30"
    worktree = f"<<<<<<< H\n{current}\n=======\n{base}\n>>>>>>> b\n"
    unit = _unit(base, current, base, worktree, span=(0, 4))
    cand = _candidate("timeout = 0  # was 30")
    res = _engine().verify(unit, cand)
    assert res.features.get("dropped_a_side") is True or any(
        w.validator == "both_sides_represented" for w in res.warnings
    ), res.features


def test_r41_ast_preservation_no_stale_span_on_line_shift():
    """r41 (MED): ``AstPreservationValidator`` reused the original ``marker_span``
    against the SPLICED text. When the resolution changed the line count (a
    5-line marker block resolved to 1 line), every subsequent line shifted up,
    so a sibling node that was OUTSIDE the original span became INSIDE the stale
    span and was dropped from the outside fingerprint → a spurious mismatch
    (false FAIL the model could never satisfy).

    Here a CORRECT 1-line merge of a 5-line conflict block is followed by a
    sibling function; the AST-preservation check must PASS (the sibling is
    untouched outside the span)."""
    from capybase.adapters import structural as S
    worktree = (
        "def greet():\n"
        "<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n"
        ">>>>>>> b\n"
        "\n"
        "def farewell():\n    return 'bye'\n"
    )
    unit = _unit(
        "def greet():\n    return 'hi'\n\ndef farewell():\n    return 'bye'\n",
        "    return 'hi'",
        "    return 'howdy'",
        worktree,
        span=(1, 5),
    )
    # A correct merge: both returns combined into one line (5-line block → 1 line).
    cand = _candidate("    return ('hi', 'howdy')")
    # Compute base_outside the way the production extractor does (worktree,
    # markers blanked) and set it on the unit's structural metadata.
    from capybase.verification import _blank_markers, VerificationContext, AstPreservationValidator
    base_outside, _ = S.fingerprint_region(_blank_markers(worktree, "python"), "python", (1, 5))
    unit.structural_metadata["ast_fingerprint_base_outside"] = base_outside
    ctx = VerificationContext(unit=unit, candidate=cand, config=ValidationConfig())
    result = AstPreservationValidator().verify(ctx)
    assert result.passed, (
        f"stale marker_span → false FAIL on a correct line-shifting merge: "
        f"{result.message}"
    )


# ---------------------------------------------------------------------------
# RR-N-42 — the injection guard's two-orientation allowance: the blanked
# baseline keeps only the FIRST side (current) live, so exact sequence
# equality hard-rejected resolutions adopting the REPLAYED side's
# top-level entity, dropping current's, or merging both. The allowed
# count per identity is the elementwise max over both orientations of
# the file; injections and duplicates are still caught.
# ---------------------------------------------------------------------------

def _rr_n42_ctx(resolved):
    """A top-level conflict block: current adds cur_fn, replayed adds
    rep_fn, both sides' functions absent from base. Returns the verified
    result for the given resolution text."""
    from capybase.adapters import structural as S
    from capybase.verification import (
        _blank_markers, VerificationContext, AstPreservationValidator)
    worktree = (
        "def greet():\n    return 'hi'\n\n"
        "<<<<<<< H\ndef cur_fn():\n    return 1\n"
        "=======\ndef rep_fn():\n    return 2\n>>>>>>> b\n"
        "\ndef farewell():\n    return 'bye'\n"
    )
    base = "def greet():\n    return 'hi'\n\ndef farewell():\n    return 'bye'\n"
    unit = _unit(base, "def cur_fn():\n    return 1",
                 "def rep_fn():\n    return 2", worktree, span=(3, 9))
    unit.structural_metadata["ast_fingerprint_base_outside"] = \
        S.fingerprint_region(_blank_markers(worktree, "python"), "python", (3, 9))[0]
    ctx = VerificationContext(unit=unit, candidate=_candidate(resolved),
                              config=ValidationConfig())
    return AstPreservationValidator().verify(ctx)


def test_rr_n42_adopting_replayed_top_level_entity_passes():
    """The report's discriminator: the resolution adopts the replayed
    side's new top-level function (drops current's). The blanked
    baseline carries only current's entities, so exact sequence
    equality read the adoption as a structural change and hard-failed
    with 'AST structure outside the conflict block changed after splice'
    — a false rejection of a valid resolution."""
    result = _rr_n42_ctx("def rep_fn():\n    return 2")
    assert result.passed, result.message
    assert result.features.get("ast_preserved") is True


def test_rr_n42_merging_both_sides_top_level_entities_passes():
    """The leg the report didn't name: a resolution keeping BOTH sides'
    added functions (a reasonable merge) also mismatched the exact
    sequence — extra identity plus reorder — and was hard-rejected."""
    result = _rr_n42_ctx(
        "def cur_fn():\n    return 1\n\ndef rep_fn():\n    return 2")
    assert result.passed, result.message
    assert result.features.get("ast_preserved") is True


def test_rr_n42_injected_identity_still_caught_with_sides_present():
    """The loosening must not gut the guard: an extra top-level function
    in NEITHER orientation (the true injection the guard exists for) is
    still rejected alongside a legitimately adopted replayed entity."""
    result = _rr_n42_ctx("def rep_fn():\n    return 2\n\ndef ghost():\n    pass")
    assert not result.passed
    assert result.features.get("ast_preserved") is False


def test_rr_n42_duplicate_beyond_orientation_max_still_caught():
    """The elementwise-max law preserves the old exact-equality catch of
    DUPLICATES: a resolution duplicating the outside greet (identity
    allowed once in both orientations) exceeds the allowance and is
    rejected — python would silently shadow, so this must stay caught."""
    result = _rr_n42_ctx(
        "def rep_fn():\n    return 2\n\ndef greet():\n    return 'hi'")
    assert not result.passed
    assert result.features.get("ast_preserved") is False


# ---------------------------------------------------------------------------
# Round 42 — NonEmptyResolutionValidator accepts valid deletions
# ---------------------------------------------------------------------------


def test_r42_nonempty_accepts_structural_delete_side():
    """r42 (HIGH): NonEmptyResolutionValidator rejected a valid empty deletion
    from the structural resolver's ``delete_side`` rule (and from an LLM
    confirming a deletion). The exemption only covered ``block_capture``, so a
    structural ``delete_side`` result (correct empty text for a modify/delete)
    was hard-failed, forcing an LLM retry that either keeps dead code or
    exhausts the budget. Now accepts empty text from the structural resolver
    and from a modify/delete conflict where one side is empty."""
    # A modify/delete: current deleted the block (empty), replayed kept it.
    worktree = "<<<<<<< H\n=======\n    fn kept() {}\n>>>>>>> b\n"
    unit = _unit(
        "    fn kept() {}",
        "",  # current deleted
        "    fn kept() {}",
        worktree,
        span=(0, 3),
    )
    # Structural resolver produced empty (correct deletion).
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v2",
        resolved_text="", needs_human=False,
        provenance="deterministic_structural",
    )
    res = _engine().verify(unit, cand)
    # The empty resolution is a VALID deletion — NonEmpty must NOT hard-fail it.
    assert not any(
        f.validator == "non_empty_resolution" for f in res.hard_failures
    ), f"valid structural deletion hard-failed by non_empty_resolution: {res.hard_failures}"


def test_r43_nonempty_rejects_plain_llm_empty_on_modify_delete():
    """r43 (HIGH, regression from r42): the r42 carve-out keyed the deletion
    exemption on the conflict SHAPE (``is_modify_delete``), which over-broadly
    accepted ANY empty candidate on a modify/delete — including a ``plain_llm``
    candidate that simply failed to produce text (silent wrong merge / data
    loss). A deliberate deletion is identified by MECHANISM (block-capture /
    structural-resolver provenance), not conflict shape. A plain LLM candidate
    that's empty is a model failure and must retry."""
    worktree = "<<<<<<< H\n=======\n    fn kept() {}\n>>>>>>> b\n"
    unit = _unit(
        "    fn kept() {}",
        "",  # current deleted
        "    fn kept() {}",
        worktree,
        span=(0, 3),
    )
    # A plain LLM candidate (no deletion provenance) that's empty — model failure.
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v6",
        resolved_text="", needs_human=False, provenance="plain_llm",
    )
    res = _engine().verify(unit, cand)
    assert any(
        f.validator == "non_empty_resolution" for f in res.hard_failures
    ), f"plain_llm empty candidate on modify/delete must be rejected: {res.hard_failures}"


def test_r42_nonempty_still_rejects_empty_on_normal_conflict():
    """r42 REGRESSION: an empty resolution on a NORMAL (non-modify/delete)
    conflict — where neither side is empty — must STILL be hard-failed (it's a
    model failure, not a deletion). The modify/delete carve-out must not
    over-fire."""
    worktree = "<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "    return 1", "    return 2", worktree)
    cand = _candidate("")
    res = _engine().verify(unit, cand)
    assert any(
        f.validator == "non_empty_resolution" for f in res.hard_failures
    ), "empty resolution on a normal conflict must still be rejected"


# ---------------------------------------------------------------------------
# Exclusive-choice proof classes (Phase 5)
# ---------------------------------------------------------------------------

def _unit_rust(base, current, replayed, worktree, path="src/lib.rs", metadata=None):
    """Build a Rust ConflictUnit with optional structural_metadata."""
    n_lines = len(worktree.split("\n"))
    span = (0, max(0, n_lines - 1))
    u = ConflictUnit(
        session_id="s", step_index=1, path=path, language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=worktree, marker_span=span,
    )
    if metadata:
        u = u.model_copy(update={"structural_metadata": metadata})
    return u


def test_exclusive_safe_scalar_version_bump_passes():
    """A version-string exclusive choice in a README/Cargo.toml → SAFE_SCALAR → PASS."""
    base = 'tokio = { version = "1.51.2" }'
    cur = 'tokio = { version = "1.52.2" }'
    rep = 'tokio = { version = "1.51.3" }'
    worktree = f'<<<<<<< A\n{cur}\n=======\n{rep}\n>>>>>>> B'
    metadata = {
        "conflict_features": {"commit_change_type": "config_update"},
        "merge_direction": {"kind": "both_modify"},
    }
    # Use markdown language so rust_syntax doesn't fire on the TOML content.
    n_lines = len(worktree.split("\n"))
    unit = ConflictUnit(
        session_id="s", step_index=1, path="README.md", language="markdown",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree, marker_span=(0, max(0, n_lines - 1)),
        structural_metadata=metadata,
    )
    cand = _candidate(cur)
    res = _engine().verify(unit, cand)
    assert res.passed
    assert res.features.get("exclusive_proof_class") == "SAFE_SCALAR"


def test_exclusive_structural_code_does_not_pass():
    """A struct-field-type exclusive choice in .rs → STRUCTURAL_CODE → not auto-PASS."""
    base = "struct S {\n    marker: u32,\n}"
    cur = "struct S {\n    marker: u64,\n}"
    rep = "struct S {\n    marker: i32,\n}"
    worktree = f"<<<<<<< A\n{cur}\n=======\n{rep}\n>>>>>>> B"
    metadata = {
        "conflict_features": {"touches_definition": True},
        "merge_direction": {"kind": "both_modify"},
    }
    unit = _unit_rust(base, cur, rep, worktree, path="src/lib.rs", metadata=metadata)
    cand = _candidate(cur)
    res = _engine().verify(unit, cand)
    # STRUCTURAL_CODE should NOT auto-pass — it falls through to the generic
    # preservation warning (copied_one with unresolved exclusive obligation).
    assert not res.passed or any(
        w.validator == "preservation_heuristic" for w in res.warnings
    ), "STRUCTURAL_CODE exclusive should not auto-pass"


def test_exclusive_delete_modify_does_not_pass():
    """A delete-vs-modify exclusive → DELETE_MODIFY → not auto-PASS."""
    base = "fn old_code() {}"
    cur = ""  # deleted
    rep = "fn old_code() { /* modified */ }"
    worktree = f"<<<<<<< A\n=======\n{rep}\n>>>>>>> B"
    metadata = {
        "conflict_features": {},
        "merge_direction": {"kind": "modify_delete", "deleting_side": "current"},
    }
    unit = _unit_rust(base, cur, rep, worktree, path="src/lib.rs", metadata=metadata)
    cand = _candidate("")  # model picked the deletion
    res = _engine().verify(unit, cand)
    # DELETE_MODIFY should NOT auto-pass.
    preservation = [w for w in res.warnings if w.validator == "preservation_heuristic"]
    assert len(preservation) > 0, "DELETE_MODIFY should produce a preservation warning"


def test_exclusive_generic_passes():
    """An unrecognized exclusive shape → GENERIC_EXCLUSIVE → PASS (back-compat)."""
    base = 'const VERSION: &str = "1.0";'
    cur = 'const VERSION: &str = "2.0";'
    rep = 'const VERSION: &str = "1.5";'
    worktree = f"<<<<<<< A\n{cur}\n=======\n{rep}\n>>>>>>> B"
    # No special metadata — falls through to GENERIC_EXCLUSIVE.
    unit = _unit_rust(base, cur, rep, worktree, path="src/lib.rs")
    cand = _candidate(cur)
    res = _engine().verify(unit, cand)
    assert res.passed
    assert res.features.get("exclusive_proof_class") == "GENERIC_EXCLUSIVE"


# ---------------------------------------------------------------------------
# _append_diagnostic_failure helper (dedup of cargo/manifest/lsp failure blocks)
# ---------------------------------------------------------------------------


def test_append_diagnostic_failure_builds_expected_shape():
    """The consolidated helper must produce the same VerificationFailure shape
    the three former duplicated blocks did: ``{prefix}: N new error(s): msg``
    with ``detail={"new_errors": reduced[:5], "tool": T}``."""
    from capybase.verification import _append_diagnostic_failure, VerificationFailure
    cfg = ValidationConfig(require_syntax_if_supported=True)
    hard: list[VerificationFailure] = []
    errors = ["error[E0432]: unresolved import", "error[E0599]: borrow"]
    _append_diagnostic_failure(
        errors, hard, cfg,
        validator="syntax", message_prefix="cargo check", tool="cargo",
    )
    assert len(hard) == 1
    f = hard[0]
    assert f.validator == "syntax"
    assert f.severity == "error"
    assert f.message.startswith("cargo check: 2 new error(s):")
    assert f.detail["tool"] == "cargo"
    assert len(f.detail["new_errors"]) <= 5


def test_append_diagnostic_failure_extra_detail_merged():
    """The manifest path passes ``extra_detail={"manifest": True}``; it must
    land in the detail dict alongside the standard keys."""
    from capybase.verification import _append_diagnostic_failure, VerificationFailure
    cfg = ValidationConfig(require_syntax_if_supported=True)
    hard: list[VerificationFailure] = []
    _append_diagnostic_failure(
        ["err1"], hard, cfg,
        validator="syntax", message_prefix="cargo check", tool="cargo",
        extra_detail={"manifest": True},
    )
    assert hard[0].detail["manifest"] is True
    assert hard[0].detail["tool"] == "cargo"


def test_append_diagnostic_failure_respects_gate():
    """When ``require_gate=True`` and ``require_syntax_if_supported=False``,
    no failure is appended (the cargo syntax/manifest paths are gated)."""
    from capybase.verification import _append_diagnostic_failure, VerificationFailure
    cfg = ValidationConfig(require_syntax_if_supported=False)
    hard: list[VerificationFailure] = []
    _append_diagnostic_failure(
        ["err1"], hard, cfg,
        validator="syntax", message_prefix="cargo check", tool="cargo",
        require_gate=True,
    )
    assert hard == []


def test_append_diagnostic_failure_no_gate_for_lsp():
    """The LSP path passes ``require_gate=False`` — failures append regardless
    of ``require_syntax_if_supported`` (matching the former ``if new_errors:``
    guard)."""
    from capybase.verification import _append_diagnostic_failure, VerificationFailure
    cfg = ValidationConfig(require_syntax_if_supported=False)
    hard: list[VerificationFailure] = []
    _append_diagnostic_failure(
        ["err1"], hard, cfg,
        validator="lsp_diagnostics", message_prefix="LSP introduced",
        tool="rust-analyzer", require_gate=False,
    )
    assert len(hard) == 1
    assert hard[0].detail["tool"] == "rust-analyzer"


def test_append_diagnostic_failure_calls_reduce_cascade_once(monkeypatch):
    """Regression: the former duplicated blocks called ``reduce_cascade_errors``
    TWICE per failure (once for the message truncation, once for the detail
    dict). The consolidated helper computes it ONCE."""
    import capybase.verification as vmod
    calls = {"n": 0}
    real = vmod.reduce_cascade_errors
    def counting(errors, *, max_root_causes=3):
        calls["n"] += 1
        return real(errors, max_root_causes=max_root_causes)
    monkeypatch.setattr(vmod, "reduce_cascade_errors", counting)
    cfg = ValidationConfig(require_syntax_if_supported=True)
    hard: list = []
    # Call via the module so the helper's global lookup sees the monkeypatch.
    vmod._append_diagnostic_failure(
        ["e1", "e2", "e3", "e4"], hard, cfg,
        validator="syntax", message_prefix="cargo check", tool="cargo",
    )
    assert calls["n"] == 1, f"expected 1 reduce_cascade_errors call, got {calls['n']}"


def test_py_compile_errors_keeps_only_diagnostic_lines():
    """The merged _py_compile_errors (EXTEND-94): empty on success, and on
    failure keeps ONLY the Error/Warning-bearing lines (the delta key) —
    `File "<tmp>", line N` and caret lines are excluded (their temp paths
    shift between runs and would poison the baseline-vs-after comparison)."""
    from capybase.verification import _py_compile_errors
    assert _py_compile_errors("x = 1\n") == []
    errs = _py_compile_errors("def f(:\n    pass\n")
    assert errs and all("Error" in e for e in errs), errs
    assert not any(e.startswith("File") for e in errs), errs
    # The last-resort branch: a failure with no Error/Warning line still
    # returns something non-empty (never masks a compile failure).
    assert _py_compile_errors("") == []  # empty source compiles fine


def test_rr45rb_delta_carries_the_line_for_attribution():
    """FU-RR45R-b': the diagnostic delta's messages carry the error LINE
    (never the dedup KEY) — whole-file fault attribution reads it back
    from the failure's new_errors detail. Without it a cargo error was
    lineless ("expected item, found keyword `let`"), attribution
    returned -1, and the legacy last-unit fallback fed a COMPOSITION-
    owned error into a unit-scoped repair (polars-0015: the model then
    'fixed' its clean candidate by removing a semicolon)."""
    from capybase.adapters.lsp import Diagnostic
    from capybase.verification import compute_diagnostic_delta

    after = [Diagnostic(severity="error", code="E0750",
                        message="expected item, found keyword `let`",
                        line=552)]           # 0-based → cargo line 553
    out = compute_diagnostic_delta([], after)
    assert out == ["expected item, found keyword `let` (line 553)"]
    # the KEY stays the bare message: the same error in baseline (at a
    # different line) still suppresses the candidate's copy
    baseline = [Diagnostic(severity="error", code="E0750",
                           message="expected item, found keyword `let`",
                           line=410)]
    assert compute_diagnostic_delta(baseline, after) == []
    # span-less diagnostics (line 0 = the cargo runner's default) stay
    # bare — no fabricated locations
    bare = [Diagnostic(severity="error", code="E0750", message="link fail",
                       line=0)]
    assert compute_diagnostic_delta([], bare) == ["link fail"]


def test_rr45rb_parse_failure_line_reads_new_errors_detail():
    """FU-RR45R-b': parse_failure_line's new_errors arm — the packed
    diagnostic-delta failure ("cargo check: N new error(s): ...") points
    at its FIRST new error's line, both the '(line N)' form and the raw
    gcc/cargo 'file:line:col: error' form. Pre-fix: None (the lineless
    message blinded fault attribution — the polars-0015 misroute)."""
    from capybase.orchestrator import _parse_failure_line

    class _Fail:
        def __init__(self, message, detail=None):
            self.message = message
            self.detail = detail or {}

    packed = _Fail(
        "cargo check: 1 new error(s): expected item, found keyword `let`",
        detail={"new_errors": [
            "expected item, found keyword `let` (line 553)"],
            "tool": "cargo"})
    assert _parse_failure_line(packed) == 553
    raw = _Fail(
        "cc_build_command: 1 new error(s): syntax",
        detail={"new_errors": [
            "src/foo.c:41:5: error: expected expression before '}' token"]})
    assert _parse_failure_line(raw) == 41
    # lineless stays lineless (the pre-fix world — pinned as the floor)
    blind = _Fail(
        "cargo check: 1 new error(s): expected item",
        detail={"new_errors": ["expected item"], "tool": "cargo"})
    assert _parse_failure_line(blind) is None
    # structured detail still outranks the new_errors arm
    top = _Fail("x", detail={"brace_imbalance_line": 9, "new_errors": [
        "anything (line 1)"]})
    assert _parse_failure_line(top) == 9


def test_rr17_11_trailing_newline_does_not_drift_the_spliced_span():
    """RR17-11: the post-splice span counted the resolution's lines
    with a raw split('\\n') — the trailing terminator counted as a
    line, so a newline-terminated resolution spanned one line MORE
    than the splice actually inserted, the first UNTOUCHED code line
    below the conflict was classified INSIDE, dropped from the
    outside fingerprint, and a fully correct merge FALSE-FAILED
    (probe pre-fix with an adjacent sibling function). The count now
    rides the splice's OWN model (_resolved_splice_lines — the one
    shared helper; splitlines() would be a different boundary class
    than the join model, the RR3-12 law)."""
    from capybase.adapters import structural as S
    from capybase.verification import (
        _blank_markers, VerificationContext, AstPreservationValidator,
        ValidationConfig,
    )
    worktree = (
        "def greet():\n"
        "<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n"
        ">>>>>>> b\n"
        "def farewell():\n    return 'bye'\n"
    )
    unit = _unit(
        "def greet():\n    return 'hi'\n"
        "def farewell():\n    return 'bye'\n",
        "    return 'hi'", "    return 'howdy'", worktree, span=(1, 5))
    cand = _candidate("    return ('hi', 'howdy')\n")   # trailing \n
    base_outside, _ = S.fingerprint_region(
        _blank_markers(worktree, "python"), "python", (1, 5))
    unit.structural_metadata["ast_fingerprint_base_outside"] = base_outside
    ctx = VerificationContext(unit=unit, candidate=cand,
                              config=ValidationConfig())
    result = AstPreservationValidator().verify(ctx)
    assert result.passed, (
        f"trailing-newline drift → false FAIL on a correct merge: "
        f"{result.message}")
    # the no-newline shape stays green (the r41 law, both sides)
    cand2 = _candidate("    return ('hi', 'howdy')")
    ctx2 = VerificationContext(
        unit=unit, candidate=cand2, config=ValidationConfig())
    assert AstPreservationValidator().verify(ctx2).passed


def test_an_empty_resolution_takes_the_splicer_s_inverted_span():
    """A conflict block resolved to nothing is a whole-block delete, and
    empty resolutions are deliberately admitted for several mechanisms.
    The splicer gives an empty resolution an inverted span that contains
    nothing. The validator derived the span's end by its own arithmetic,
    clamped at zero, so the delete spanned one line: the first line after
    the deleted block. A ``def`` opening there was classed as straddling
    the span and demoted in the outside fingerprint, and a correct
    deletion failed as a change outside the conflict block. The span and
    the text now come from the splicer together."""
    from capybase.adapters import structural as S
    from capybase.verification import (
        _blank_markers, VerificationContext, AstPreservationValidator,
        ValidationConfig,
    )
    worktree = (
        "<<<<<<< H\n"
        "def greet():\n    return 'hi'\n"
        "=======\n"
        "def other():\n    return 'howdy'\n"
        ">>>>>>> b\n"
        "def farewell():\n    return 'bye'\n"
    )
    unit = _unit("", "def greet():\n    return 'hi'",
                 "def other():\n    return 'howdy'", worktree, span=(0, 6))
    base_outside, _ = S.fingerprint_region(
        _blank_markers(worktree, "python"), "python", (0, 6))
    unit.structural_metadata["ast_fingerprint_base_outside"] = base_outside
    ctx = VerificationContext(unit=unit, candidate=_candidate(""),
                              config=ValidationConfig())
    result = AstPreservationValidator().verify(ctx)
    assert result.passed, (
        f"a whole-block delete before a def read as an outside change: "
        f"{result.message}")
    assert result.features.get("ast_preserved") is True


def test_rr17_13_symlinks_survive_the_worktree_swap():
    """RR17-13: temp_worktree_file read `exists()` for its saved
    state — a BROKEN symlink reads as not-existing, so the swap
    replaced the link with a regular file and the finally UNLINKED
    it: the tracked symlink was permanently destroyed (probe
    pre-fix). A VALID link had the temp text written THROUGH it,
    mutating whatever the link points at. Links are unlinked for the
    swap and re-created on restore; their bytes never ride `saved`.
    (The report's permission leg is NOT reproducible — write_text
    truncates the existing inode in place and the 0o755 mode
    survives; verified in this pin's control.)"""
    import os
    import tempfile
    from pathlib import Path
    from capybase.verification import temp_worktree_file

    d = Path(tempfile.mkdtemp(prefix="rr17-13-"))
    try:
        # the victim: a broken symlink is preserved byte-for-link
        # (the target name is UNIQUE per run — a pre-existing target
        # anywhere on the resolution path would mask the disease)
        link = d / "link.sh"
        os.symlink(f"missing-{os.getpid()}", link)
        with temp_worktree_file(d, "link.sh", "temp\n"):
            assert (d / "link.sh").is_file()   # swapped: a real file
        assert link.is_symlink()
        assert os.readlink(link) == f"missing-{os.getpid()}"
        # and the broken target was NOT materialized by the swap
        assert not (d / f"missing-{os.getpid()}").exists()

        # a VALID link: the link survives, its TARGET untouched
        real = d / "real.txt"
        real.write_text("original\n")
        link2 = d / "link2.txt"
        os.symlink("real.txt", link2)
        with temp_worktree_file(d, "link2.txt", "temp\n"):
            pass
        assert link2.is_symlink()
        assert real.read_text() == "original\n"

        # the regular-file round trip: content AND mode preserved
        f = d / "run.sh"
        f.write_text("#!/bin/sh\nhi\n")
        f.chmod(0o755)
        with temp_worktree_file(d, "run.sh", "temp\n"):
            pass
        assert f.read_text() == "#!/bin/sh\nhi\n"
        assert f.stat().st_mode & 0o777 == 0o755
    finally:
        import shutil
        shutil.rmtree(d)
