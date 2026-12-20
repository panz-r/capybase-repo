"""Tests for targeted CEGIS repair (Step 4 of the multi-request pipeline).

When a candidate fails a validator, the repair loop sends the broken candidate
back to the model alongside the exact error, asking for a surgical fix rather
than full regeneration. A 3B model is highly capable of fixing its own minor
errors when shown the code + the error.
"""

from __future__ import annotations

from capybase.adapters.llm_openai import LLMResponse
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationFailure,
)
from capybase.config import ModelConfig
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import (
    PROMPT_REPAIR,
    PROMPT_RETRY,
    ResolutionEngine,
    build_repair_prompt,
)


class FakeClient:
    def __init__(self, responses):
        self._r = list(responses)
        self._i = 0
        self.calls = []

    def complete(self, messages, **kw):
        self.calls.append({"messages": messages, **kw})
        t = self._r[self._i % len(self._r)]
        self._i += 1
        return LLMResponse(text=t, raw={"_accumulated": {"finish_reason": "stop"}})


def _unit():
    worktree = "def f():\n<<<<<<< H\n    return 0\n=======\n    return 9\n>>>>>>> b\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def _ctx():
    return ResolveContextBuilder().build(_unit())


def _candidate(text="    return [0, 9"):
    return CandidateResolution(
        candidate_id="c1", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v6",
        resolved_text=text,
    )


def _failures():
    return [
        VerificationFailure(
            validator="syntax", severity="error",
            message="unexpected EOF while parsing",
            detail={"line": 1, "column": 18},
        )
    ]


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------


def test_repair_prompt_includes_previous_attempt():
    cand = _candidate()
    prompt = build_repair_prompt(_unit(), _ctx(), cand, _failures())
    assert "YOUR PREVIOUS ATTEMPT" in prompt
    assert "return [0, 9" in prompt  # the broken code is shown
    assert "unexpected EOF" in prompt  # the error is shown
    assert "line: 1" in prompt  # structured detail


def test_repair_prompt_carries_the_projection_notice():
    """The repair prompt renders the separator-projected sides like the
    resolve prompt does, so it leads its sides block with the same
    projection notice — the repair leg is where a small model is most
    likely to echo the projection newlines into resolved_text."""
    unit = _unit()
    unit.structural_metadata["diff3_projected"] = {
        "current": "    return 0", "base": "    pass", "replayed": "    return 9"}
    prompt = build_repair_prompt(unit, _ctx(), _candidate(), _failures())
    assert "alignment only" in prompt


def _multi_hunk_rust_unit():
    """A multi-hunk Rust conflict (struct + impl): base is the full file, the
    sides are narrow conflict-block fragments — the case that triggers the
    multi-hunk file-structure-only annotation path in _structural_context_block.
    Mirrors the rust_impl live-eval scenario."""
    base = (
        "pub struct Config {\n    pub name: String,\n    pub max_retries: u32,\n}\n\n"
        "impl Config {\n    pub fn new() -> Self {\n        Config {\n"
        '            name: "capybase".to_string(),\n            max_retries: 3,\n        }\n    }\n\n'
        '    pub fn label(&self) -> String {\n'
        '        format!("{} (retries={})", self.name, self.max_retries)\n    }\n}\n'
    )
    return ConflictUnit(
        session_id="s", step_index=1, path="src/config.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="            max_retries: 5,"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="            max_retries: 3,\n            timeout_ms: 10000,"),
        original_worktree_text=base, marker_span=(8, 10),
        # The extractor's answer for the enclosing node, as the structural
        # enrichment sets it from the worktree text; the inventory names
        # that, never a base-file search for the worktree row.
        enclosing_symbol="pub fn new() -> Self {",
    )


def test_repair_preserve_directive_is_tentative_multihunk():
    """The 'Required: preserve ALL units' DIRECTIVE is tentative: shown on the
    first repair (attempt 0), omitted on subsequent repairs (attempt >= 1). But
    the file-structure INVENTORY (unit list, enclosing unit) stays on all
    attempts — it's orientation the model needs every time.

    Only the preserve directive is gated, because a small model can take it too
    literally on a second repair where the correct fix may legitimately
    restructure a unit (inlining, splitting). The structure inventory doesn't
    have that risk."""
    unit = _multi_hunk_rust_unit()
    ctx = ResolveContextBuilder().build(unit)
    cand = _candidate()
    failures = _failures()
    first = build_repair_prompt(unit, ctx, cand, failures, attempt=0)
    second = build_repair_prompt(unit, ctx, cand, failures, attempt=1)
    # Structure inventory present on BOTH attempts.
    assert "STRUCTURAL CONTEXT" in first
    assert "STRUCTURAL CONTEXT" in second
    assert "File structure:" in first
    assert "File structure:" in second
    assert "This conflict is inside:" in first
    assert "This conflict is inside:" in second
    # Preserve directive: present on attempt 0, ABSENT on attempt 1.
    assert "Required: preserve ALL units" in first
    assert "Required: preserve ALL units" not in second


def test_repair_structure_inventory_always_present():
    """The structural-context BLOCK (file structure, unit changes) is always
    shown regardless of attempt — only the preserve directive is tentative."""
    unit = _multi_hunk_rust_unit()
    ctx = ResolveContextBuilder().build(unit)
    cand = _candidate()
    failures = _failures()
    for attempt in (0, 1, 2, 3):
        prompt = build_repair_prompt(unit, ctx, cand, failures, attempt=attempt)
        assert "STRUCTURAL CONTEXT" in prompt, f"attempt {attempt} missing structure"
        assert "File structure:" in prompt, f"attempt {attempt} missing file structure"


def test_repair_prompt_says_fix_not_rewrite():
    prompt = build_repair_prompt(_unit(), _ctx(), _candidate(), _failures())
    assert "fix" in prompt.lower()
    assert "do not rewrite from scratch" in prompt.lower()


def test_repair_prompt_requires_plan_before_fix():
    """Self-correction plan step: the repair prompt forces the
    model to reason about WHY each failure happened + the fix BEFORE emitting
    resolved_text — internalizing the critic feedback so retries converge
    instead of reproducing the same mistake. The plan is a `plan` field the
    candidate parser preserves for audit."""
    prompt = build_repair_prompt(_unit(), _ctx(), _candidate(), _failures())
    assert "plan" in prompt.lower()
    # Asks the model to state why + the fix per failure, then emit the code.
    assert "why" in prompt.lower()  # RR46-51: the left arm subsumed by the right
    # The JSON schema includes the plan field.
    assert '"plan"' in prompt


def test_repair_plan_field_is_captured_on_candidate():
    """A model response that includes a `plan` field is parsed and stored on the
    CandidateResolution as repair_plan (auditable), and resolved_text is still
    extracted correctly — the plan field doesn't disrupt the candidate contract."""
    client = FakeClient([
        '{"plan": "The syntax error is an unclosed bracket; I will close it at line 1.", '
        '"resolved_text": "    return [0, 9]", "explanation": "closed bracket"}'
    ])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(
        _unit(), _ctx(), failures=_failures(), prev_candidate=_candidate()
    )
    assert len(cands) == 1
    assert cands[0].resolved_text == "    return [0, 9]"
    assert "unclosed bracket" in cands[0].repair_plan


# ---------------------------------------------------------------------------
# SEARCH/REPLACE focused repair (§3): the model emits targeted edits against the
# previous attempt instead of reproducing the whole resolved_text.
# ---------------------------------------------------------------------------

from capybase.resolution_engine import apply_search_replace  # noqa: E402


def test_apply_search_replace_single_edit():
    out, warns = apply_search_replace("def f():\n    return 1\n", [{"search": "return 1", "replace": "return 2"}])
    assert out == "def f():\n    return 2\n"
    assert warns == []


def test_apply_search_replace_multiple_edits_in_order():
    out, warns = apply_search_replace("a=1\nb=2\n", [
        {"search": "a=1", "replace": "a=10"},
        {"search": "b=2", "replace": "b=20"},
    ])
    assert out == "a=10\nb=20\n"
    assert warns == []


def test_apply_search_replace_not_found_warns_and_skips():
    out, warns = apply_search_replace("def f():\n    return 1\n", [{"search": "nope", "replace": "x"}])
    assert out == "def f():\n    return 1\n"  # unchanged
    assert len(warns) == 1 and "not found" in warns[0]


def test_apply_search_replace_all_missed_returns_prev_unchanged():
    out, warns = apply_search_replace("abc", [{"search": "x", "replace": "y"}, {"search": "z", "replace": "w"}])
    assert out == "abc"
    assert len(warns) == 2


def test_apply_search_replace_empty_search_skipped():
    out, warns = apply_search_replace("x", [{"search": "", "replace": "y"}])
    assert out == "x"
    assert "empty search" in warns[0]


def test_apply_search_replace_string_edit_skipped():
    """A malformed edit (a string instead of a dict) is skipped, not crashed on.

    Small models sometimes emit edits as bare strings instead of
    {"search": ..., "replace": ...} objects. The parser must degrade to the
    full-resolved_text fallback, not crash the retry loop."""
    out, warns = apply_search_replace("def f():\n    1\n", [
        "def f():\n    1\n",  # string instead of dict
        {"search": "1", "replace": "2"},
    ])
    assert out == "def f():\n    2\n"  # second (valid) edit still applies
    assert "not an object" in warns[0]


def test_apply_search_replace_folds_non_breaking_spaces_from_the_model():
    """The applier is the one intake of every model-authored edit, so the
    model-space fold is its: a non-breaking space in either half folds to
    a space unless the text being edited carries one of its own. It used
    to enter the result verbatim through ``replace``, while a ``search``
    carrying one still applied through the whitespace-normalized match."""
    prev = "int a = 1;\nint b = 2;\n"
    out, warns = apply_search_replace(
        prev, [{"search": "int b = 2;", "replace": "int\u00a0b = 3;"}])
    assert (out, warns) == ("int a = 1;\nint b = 3;\n", [])
    out, warns = apply_search_replace(
        prev, [{"search": "int\u00a0b = 2;", "replace": "int b = 3;"}])
    assert (out, warns) == ("int a = 1;\nint b = 3;\n", [])


def test_apply_search_replace_leaves_a_files_own_non_breaking_space_alone():
    own = "s = 'a\u00a0b'\n"
    out, warns = apply_search_replace(
        own, [{"search": "s = 'a\u00a0b'", "replace": "t = 'a\u00a0b'"}])
    assert (out, warns) == ("t = 'a\u00a0b'\n", [])


def test_repair_prompt_forces_full_mode():
    """The repair prompt forces FULL mode (complete replacement text) — no
    EDIT/search-replace mode. Small models are unreliable at exact substring
    matching, so the prompt asks for the full corrected text only."""
    prompt = build_repair_prompt(_unit(), _ctx(), _candidate(), _failures())
    assert "resolved_text" in prompt
    # EDIT mode (search/replace) is NOT offered.
    assert '"edits"' not in prompt
    assert "EDIT mode" not in prompt
    assert "SEARCH/REPLACE" not in prompt


def test_repair_edit_mode_applies_to_previous_attempt():
    """A repair response with `edits` (edit mode) → the edits are applied to the
    previous attempt's resolved_text; the candidate carries the applied result."""
    prev = _candidate()  # resolved_text = "    return [0, 9" (unclosed bracket)
    client = FakeClient([
        '{"edits": [{"search": "return [0, 9", "replace": "return [0, 9]"}], '
        '"plan": "close the bracket", "explanation": "added ]"}'
    ])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(_unit(), _ctx(), failures=_failures(), prev_candidate=prev)
    assert len(cands) == 1
    # The edit was applied: the bracket is now closed.
    assert cands[0].resolved_text == "    return [0, 9]"


def test_repair_full_mode_still_works():
    """A repair response with `resolved_text` (full mode, no edits) → unchanged
    behavior: the candidate carries the model's full resolved_text."""
    client = FakeClient(['{"resolved_text": "    return [0, 9]", "explanation": "full rewrite"}'])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(_unit(), _ctx(), failures=_failures(), prev_candidate=_candidate())
    assert len(cands) == 1
    assert cands[0].resolved_text == "    return [0, 9]"


def test_repair_edit_mode_all_missed_falls_back_to_full():
    """When edits are present but ALL miss, fall back to the model's resolved_text
    (full mode) if provided — graceful degradation, never empty/garbage."""
    prev = _candidate()
    client = FakeClient([
        '{"edits": [{"search": "NONEXISTENT", "replace": "x"}], '
        '"resolved_text": "    return [0, 9]", "explanation": "fallback to full"}'
    ])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(_unit(), _ctx(), failures=_failures(), prev_candidate=prev)
    assert len(cands) == 1
    # Edits all missed → fall back to the provided full resolved_text.
    assert cands[0].resolved_text == "    return [0, 9]"



# ---------------------------------------------------------------------------
# Engine integration
# ---------------------------------------------------------------------------


def test_propose_uses_repair_prompt_with_prev_candidate():
    client = FakeClient(['{"resolved_text": "    return [0, 9]"}'])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(
        _unit(), _ctx(), failures=_failures(), prev_candidate=_candidate()
    )
    assert len(cands) == 1
    assert cands[0].prompt_version == PROMPT_REPAIR
    # The prompt sent to the model should include the broken code.
    sent_prompt = client.calls[0]["messages"][1]["content"]
    assert "return [0, 9" in sent_prompt


def test_propose_uses_retry_prompt_without_prev_candidate():
    client = FakeClient(['{"resolved_text": "    return [0, 9]"}'])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(_unit(), _ctx(), failures=_failures())
    assert cands[0].prompt_version == PROMPT_RETRY
    # The retry prompt does NOT include a "previous attempt" section.
    sent_prompt = client.calls[0]["messages"][1]["content"]
    assert "YOUR PREVIOUS ATTEMPT" not in sent_prompt


def test_propose_uses_retry_prompt_when_prev_candidate_empty():
    """If the previous candidate has no resolved_text (parse failure), fall
    back to the full retry prompt — there's nothing to repair."""
    empty_cand = _candidate(text="")
    client = FakeClient(['{"resolved_text": "    return 1"}'])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(
        _unit(), _ctx(), failures=_failures(), prev_candidate=empty_cand
    )
    assert cands[0].prompt_version == PROMPT_RETRY


def test_propose_uses_resolve_prompt_without_failures():
    client = FakeClient(['{"resolved_text": "    return 1"}'])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(_unit(), _ctx())  # no failures, no prev_candidate
    assert cands[0].prompt_version == "resolve_text_block.v6"


# ---------------------------------------------------------------------------
# CEGIS resilience: no-op edit detection, escape hatch, CoT ordering
# ---------------------------------------------------------------------------


def test_apply_search_replace_detects_noop_edit():
    """A SEARCH/REPLACE where search == replace is a no-op — the model is
    signaling it can't find anything to fix. The edit is skipped and a warning
    is recorded so the caller can detect 'all edits were no-ops'."""
    from capybase.resolution_engine import apply_search_replace
    applied, warnings = apply_search_replace("hello world", [
        {"search": "hello", "replace": "hello"},  # no-op
        {"search": "world", "replace": "planet"},  # real
    ])
    assert applied == "hello planet"
    assert any("no-op" in w for w in warnings)


def test_apply_search_replace_all_noops_produces_warning():
    """When every edit is a no-op, the result is unchanged and all warnings
    carry the no-op marker — _apply_repair_edits reads this to set
    failure_kind='no_op_repair'."""
    from capybase.resolution_engine import apply_search_replace
    applied, warnings = apply_search_replace("hello world", [
        {"search": "hello", "replace": "hello"},
        {"search": "world", "replace": "world"},
    ])
    assert applied == "hello world"
    assert len(warnings) == 2
    assert all("no-op" in w for w in warnings)


def test_repair_prompt_has_validator_escape_hatch():
    """The repair prompt includes the suspected_validator_error escape hatch
    field and the validator-context explanation (HOW YOUR CODE IS TESTED)."""
    prompt = build_repair_prompt(_unit(), _ctx(), _candidate(), _failures())
    assert "suspected_validator_error" in prompt
    assert "HOW YOUR CODE IS TESTED" in prompt
    assert "VALIDATOR FEEDBACK ANOMALIES" in prompt


def test_resolve_prompt_has_cot_before_code():
    """The resolve schema puts merge_analysis BEFORE resolved_text so the model
    reasons about the merge before generating code (front-loaded CoT)."""
    from capybase.resolution_engine import build_resolve_prompt
    prompt = build_resolve_prompt(_unit(), _ctx())
    analysis_pos = prompt.find('"merge_analysis"')
    resolved_pos = prompt.find('"resolved_text"')
    assert analysis_pos > 0, "merge_analysis field missing from schema"
    assert resolved_pos > 0, "resolved_text field missing from schema"
    assert analysis_pos < resolved_pos, "merge_analysis must come before resolved_text"


def test_candidate_parses_suspected_validator_error():
    """The candidate parser extracts suspected_validator_error from the model's
    JSON response."""
    client = FakeClient([
        '{"plan": "code is correct", "edits": [], "resolved_text": "    return 1", '
        '"explanation": "snippet is valid", "suspected_validator_error": true, '
        '"self_reported_confidence": 0.9}'
    ])
    cfg = ModelConfig(samples=1)
    engine = ResolutionEngine(cfg, client=client)
    cands = engine.propose(
        _unit(), _ctx(),
        failures=[VerificationFailure(validator="rust_syntax", message="error")],
        prev_candidate=_candidate(),
    )
    assert cands[0].suspected_validator_error is True


def test_risk_escalates_on_no_op_repair():
    """The risk engine escalates immediately when failure_kind == 'no_op_repair'
    — retrying would produce the identical candidate (infinite loop)."""
    from capybase.risk import RiskEngine
    from capybase.verification import VerificationResult
    vr = VerificationResult(
        candidate_id="c1", unit_id="u", passed=False,
        hard_failures=[], warnings=[], features={"language": "rust"},
    )
    engine = RiskEngine()
    decision = engine.decide(vr, retry_count=0, failure_kind="no_op_repair")
    assert decision.action == "escalate"


def test_risk_escalates_on_suspected_validator_error():
    """The risk engine escalates immediately when the model flags
    suspected_validator_error on a candidate that genuinely failed a hard
    validator check — the candidate is preserved for human review. (Monotonic
    pass-state: suspicion is gated on ``not passed``; a passing candidate with
    no hard failures cannot be escalated by suspicion alone — see
    test_risk.test_passing_candidate_not_escalated_by_suspicion.)"""
    from capybase.risk import RiskEngine
    from capybase.verification import VerificationResult
    vr = VerificationResult(
        candidate_id="c1", unit_id="u", passed=False,
        hard_failures=[VerificationFailure(
            validator="rust_syntax", severity="error",
            message="error: expected one of `!`, `(`, found keyword `pub`",
        )],
        warnings=[], features={"language": "rust"},
    )
    engine = RiskEngine()
    decision = engine.decide(vr, retry_count=0, suspected_validator_error=True)
    assert decision.action == "escalate"


# ---------------------------------------------------------------------------
# CEGIS convergence detection (Issue 4 from the live realworld eval)
# ---------------------------------------------------------------------------


def test_normalize_for_convergence_collapses_cosmetic_variation():
    """The convergence-detection normalizer strips comments + collapses
    whitespace + sorts tokens, so two candidates that differ only cosmetically
    (whitespace, comment reordering) hash to the same value. This is what lets
    the convergence backstop catch cycling the exact-hash oscillation backstop
    misses."""
    from capybase.orchestrator import _normalize_for_convergence
    # Two candidates: same code, different whitespace + a comment added.
    a = "fn foo() {\n    let x = 1;\n    bar(x)\n}\n"
    b = "fn foo() {\n  let x = 1;  // added comment\n  bar(x)\n}\n"
    na = _normalize_for_convergence(a, "rust")
    nb = _normalize_for_convergence(b, "rust")
    assert na == nb, (
        f"cosmetic variation should normalize equal:\n  {na!r}\n  {nb!r}"
    )


def test_normalize_for_convergence_distinguishes_real_changes():
    """Regression guard: two candidates with GENUINELY different code (a real
    semantic change) must NOT normalize to the same value — the convergence
    backstop must not fire on legitimate retry variation."""
    from capybase.orchestrator import _normalize_for_convergence
    a = "fn foo() {\n    let x = 1;\n}\n"
    b = "fn foo() {\n    let x = 2;\n}\n"  # different value
    na = _normalize_for_convergence(a, "rust")
    nb = _normalize_for_convergence(b, "rust")
    assert na != nb, (
        f"real value change should normalize differently:\n  {na!r}\n  {nb!r}"
    )


def test_normalize_distinguishes_string_values():
    """V7 regression: string-literal value changes must NOT normalize equal.

    The bug: the normalizer blanked string contents then sorted tokens into a
    bag, so ``let x = "1.28.1"`` and ``let x = "1.29.0"`` hashed identically.
    This caused byte-identical candidates to be flagged as "cosmetic cycling"
    and escalated (tokio-0062/0080/0114). String values are real semantic
    content — a version bump is a genuine change."""
    from capybase.orchestrator import _normalize_for_convergence
    a = 'fn foo() {\n    let x = "1.28.1";\n}\n'
    b = 'fn foo() {\n    let x = "1.29.0";\n}\n'
    na = _normalize_for_convergence(a, "rust")
    nb = _normalize_for_convergence(b, "rust")
    assert na != nb, (
        f"string value change should normalize differently:\n  {na!r}\n  {nb!r}"
    )


def test_normalize_cargo_toml_version_line():
    """V7 regression: Cargo.toml/README.md version-string conflicts.

    The exact failing pattern: ``tokio = { version = "1.28.1", ... }`` vs
    ``... "1.20.3" ...`` normalized identically because string contents were
    erased. These must normalize differently — the version IS the conflict."""
    from capybase.orchestrator import _normalize_for_convergence
    a = 'tokio = { version = "1.28.1", features = ["full"] }'
    b = 'tokio = { version = "1.20.3", features = ["full"] }'
    na = _normalize_for_convergence(a, "rust")
    nb = _normalize_for_convergence(b, "rust")
    assert na != nb, (
        f"version string change should normalize differently:\n  {na!r}\n  {nb!r}"
    )


def test_normalize_identical_candidates_hash_same():
    """V7 regression guard: byte-identical candidates must NOT be flagged as
    cosmetic cycling.

    The convergence guard at orchestrator.py fires only when
    ``norm_hash != cand_hash`` — for input with no comments/extra whitespace
    (a single clean line), the normalized form equals the raw form, so
    ``norm_hash == cand_hash`` and the guard correctly skips convergence.
    The buggy normalizer made norm_hash differ (by erasing strings), so the
    guard fired on identical text. After the fix, clean single-line input
    has ``norm_hash == cand_hash``."""
    from capybase.orchestrator import _normalize_for_convergence
    text = 'tokio = { version = "1.28.1", features = ["full"] }'
    # RR46-51: the VISIBLE comparison — the old sha256 wrapper cancelled
    # on both sides, making the convergence guard's comparison shape
    # invisible (and the docstring described only the guard's second
    # site). For clean single-line input normalization is IDENTITY:
    # the guard's norm-vs-raw comparison reads equal and skips.
    assert _normalize_for_convergence(text, "rust") == text, (
        _normalize_for_convergence(text, "rust"))


def test_cegis_convergence_threshold_config_exists():
    """The config field exists with the documented default (2 = fire on the 2nd
    normalized-duplicate; 0 = disabled)."""
    from capybase.config import Config
    cfg = Config()
    assert cfg.policy.cegis_convergence_threshold == 2



def test_apply_search_replace_preserves_line_start_indent():
    """s27-77: the fuzzy span map consumed a collapsed whitespace run at
    its FIRST char, so a line-anchored fuzzy edit mapped raw_start into
    the indentation and ate it ("if x:\\n<12sp>return  1" + edit
    "return 1"->"return 2" produced "if x:\\nreturn 2" — zero warnings).
    The mapped index must land at the run's END."""
    from capybase.resolution_engine import apply_search_replace
    prev = "if x:\n            return  1\ny = 3\n"
    out, warns = apply_search_replace(
        prev, [{"search": "return 1", "replace": "return 2"}])
    assert out == "if x:\n            return 2\ny = 3\n", repr(out)
    assert warns == []

    prev2 = "def f():\n    a =  1\n    b =  2\n"
    out2, _ = apply_search_replace(
        prev2, [{"search": "a = 1\n    b = 2",
                 "replace": "a = 1\n    b = 9"}])
    assert "    b = 9" in out2, repr(out2)   # replacement's own indent
    assert "def f():\na = 1" not in out2     # pre-fix corruption shape


def test_repair_edits_only_no_full_text_falls_back_to_prev():
    """s27-76's edits-only arm: when the model sends edits and NO full
    text and all edits miss, the fallback is the PREVIOUS text — not a
    success-shaped empty candidate (which burned a NonEmptyResolution
    failure)."""
    from capybase.resolution_engine import _apply_repair_edits
    cand = _candidate("")            # edits-only response: no full text
    cand._repair_edits = [{"search": "NONEXISTENT", "replace": "x"}]
    prev = _candidate("    return [0, 9]")
    out = _apply_repair_edits(cand, prev)
    assert out.resolved_text == "    return [0, 9]"
    assert out.failure_kind == ""  # not success-shaped-empty; prev is a no-op retry


def test_apply_search_replace_skips_empty_search():
    """s27-79: an empty search was caught by the pre-existing `not search`
    guard, but a WHITESPACE-ONLY search slipped through it and
    text.find("  ") matched inside the body, corrupting it (both shapes
    reproduced by the twelfth pass). Both must skip with a warning."""
    from capybase.resolution_engine import apply_search_replace
    out, warns = apply_search_replace(
        "intact body\n",
        [{"search": "", "replace": "PREPENDED GARBAGE\n"}])
    assert out == "intact body\n"
    assert any("empty search" in w for w in warns)
    out2, warns2 = apply_search_replace(
        "intact body\n",
        [{"search": "  ", "replace": "GARBAGE\n"}])
    assert out2 == "intact body\n", repr(out2)
    assert any("empty search" in w for w in warns2)


# ---------------------------------------------------------------------------
# S30-248: THE UNRESOLVED-CONFLICT TRUTH (the scikit-0005 lesson)
# ---------------------------------------------------------------------------

def test_repair_prompt_carries_unresolved_conflict_regions():
    """The repair model sees ONLY the prompt: when the file has OTHER
    unresolved marker blocks, the prompt carries their spans, side heads,
    the reported error line's relation to them, and the honest exit —
    not a generic 'the error may be elsewhere' caveat."""
    from capybase.resolution_engine import build_repair_prompt as _brp
    worktree = (
        "def f():\n"
        "<<<<<<< H\n"
        "    return 0\n"
        "=======\n"
        "    return 9\n"
        ">>>>>>> b\n"
        "\n"
        "def g():\n"
        "<<<<<<< H\n"
        "    return helper(1)\n"
        "=======\n"
        ">>>>>>> b\n"
        "\n"
        "x = broken(\n"
    )
    u = _unit()
    u = u.model_copy(update={
        "original_worktree_text": worktree,
        "marker_span": (1, 5),  # f()'s block is THIS unit; g()'s is other
    })
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message="SyntaxError: closing parenthesis ')' does not match "
                "opening parenthesis '[' (at line 1935)",
        detail={},
    )]
    prompt = _brp(u, _ctx(), _candidate(), failures, attempt=0)
    assert "unresolved conflict regions in this file" in prompt
    # the other block's span rides the SPLICED frame the failure line
    # rides: g()'s block sits at 0-based 8..11 in the worktree, and the
    # candidate (1 line over the 5-line block) shifts it to 4..7 → 5-8
    assert "lines 5-8" in prompt
    # the surviving side's head rides
    assert "CURRENT side line 1: return helper(1)" in prompt
    # the error-line relationship is stated
    assert "sit at/after line 5" in prompt
    # the honest exit is named
    assert "suspected_validator_error" in prompt
    assert "do NOT invent edits at the error line" in prompt


def test_repair_prompt_no_unresolved_section_when_alone():
    """A single-conflict file (the unit IS the only block) shows no
    unresolved-regions section — the failures are the snippet's own."""
    from capybase.resolution_engine import build_repair_prompt as _brp
    prompt = _brp(_unit(), _ctx(), _candidate(), _failures(), attempt=0)
    assert "unresolved conflict regions" not in prompt


def test_the_repair_query_shows_the_file_s_other_unresolved_block():
    """THE SHAPE of scikit-learn-history-0005 (a case that left the corpus
    on 2026-11-26 as one that cannot pass here): the unit under repair is
    an else-block with an empty HEAD side; the file's OTHER block, above
    it, is a def-signature conflict whose union the oracle took; the
    failure sits at a line below both. The repair query must SHOW the
    model the signature conflict — the fork it was never asked about
    while being told to fix that line."""
    from capybase.adapters.parsers import parse_marker_blocks
    from capybase.resolution_engine import build_repair_prompt as _brp

    sig_cur = 'def _pick_rows(self, X, dtype, how="all", copy=True):'
    sig_rep = "def _pick_rows(self, X, dtype, how, copy):"
    wt = (
        f"<<<<<<< HEAD\n{sig_cur}\n=======\n{sig_rep}\n>>>>>>> topic\n"
        "    rows = check_input(X)\n"
        "<<<<<<< HEAD\n=======\n    else:\n        return rows\n"
        ">>>>>>> topic\n")
    blocks = parse_marker_blocks(wt)
    assert len(blocks) == 2  # the split-region shape
    # the unit under repair = the LAST block (the empty-HEAD else block)
    own = blocks[-1]
    assert not (own.current_text or "").strip()
    u = ConflictUnit(
        session_id="s", step_index=1, path="sample/steps.py",
        language="python", conflict_type="UU",
        unit_id="sample/steps.py:1:2",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def _pick_rows(self, X):\n"
                                             "    rows = check_input(X)\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=own.current_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=own.replayed_text),
        original_worktree_text=wt, marker_span=own.span,
    )
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message="SyntaxError: closing parenthesis ')' does not match "
                "opening parenthesis '[' (at line 1935)",
        detail={},
    )]
    prompt = _brp(u, _ctx(), _candidate(), failures, attempt=0)
    # the def-signature block rides with BOTH side heads — the union
    # question is finally visible in the query the model actually sees
    assert sig_cur in prompt
    assert sig_rep in prompt
    assert "unresolved conflict regions" in prompt
    assert "sit at/after line" in prompt
    assert "suspected_validator_error" in prompt


def _three_block_worktree() -> str:
    """A file of three conflict blocks with shared lines between them:
    a / block 0 / b / block 1 / c / block 2 / d."""
    def _blk(n: int) -> str:
        return f"<<<<<<< A\nW{n}-cur\n=======\nW{n}-rep\n>>>>>>> B\n"

    return f"a\n{_blk(0)}b\n{_blk(1)}c\n{_blk(2)}d\n"


def _middle_unit(worktree: str) -> ConflictUnit:
    """The unit under repair: the MIDDLE block (0-based lines 7-11)."""
    return ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language="c",
        conflict_type="UU", unit_id="src/f.c:1:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="W1-cur\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="W1-rep\n"),
        original_worktree_text=worktree, marker_span=(7, 11),
    )


_SECTION_HEAD = "### unresolved conflict regions in this file"
_SECTION_TAIL = "say the failure belongs to the unresolved region."


def _unresolved_section(prompt: str) -> str:
    """The text of the unresolved-regions section alone (the sides and the
    structural inventory name the other blocks too, outside it)."""
    assert _SECTION_HEAD in prompt, "the prompt carries no unresolved-regions section"
    body = prompt.split(_SECTION_HEAD, 1)[1]
    return body[:body.index(_SECTION_TAIL) + len(_SECTION_TAIL)]


def _middle_repair(unit: ConflictUnit) -> str:
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="resolve_text_block.v6", resolved_text="1-weave\n",
    )
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message="src/f.c:4:1: error: boom", detail={})]
    return build_repair_prompt(
        unit, ResolveContextBuilder().build(unit), cand, failures, attempt=0)


def test_the_repair_prompt_names_only_the_blocks_still_in_the_judged_file():
    """A whole-file repair's prompt speaks of the file the gate judged. The
    orchestrator puts that composed buffer on the unit: the blocks it still
    carries are the unresolved ones, at their composed lines, and the
    blocks already spliced in are not named. sqlite-history-0009: seventeen
    units resolved, and the repair was told of four regions still open."""
    unit = _middle_unit(_three_block_worktree())
    # blocks 0 and 1 are spliced in; block 2 was never resolved and now
    # sits at 0-based lines 5-9 of the composed file
    unit._composed_worktree_text = (
        "a\n0-weave\nb\n1-weave\nc\n"
        "<<<<<<< A\nW2-cur\n=======\nW2-rep\n>>>>>>> B\nd\n")
    section = _unresolved_section(_middle_repair(unit))
    assert section.count("unresolved conflict block") == 1
    assert "lines 6-10: unresolved conflict block" in section
    assert "CURRENT side line 1: W2-cur" in section
    assert "REPLAYED side line 1: W2-rep" in section
    assert "W0-cur" not in section and "W0-rep" not in section


def test_a_judged_file_with_no_block_left_carries_no_unresolved_section():
    """Every block resolved: the prompt has nothing to say about other
    regions, and the exit it offered from them is not offered. Without the
    judged file the original is read, as before (a first resolution's
    repair, where the worktree file still carries the other blocks)."""
    unit = _middle_unit(_three_block_worktree())
    unit._composed_worktree_text = "a\n0-weave\nb\n1-weave\nc\n2-weave\nd\n"
    assert "unresolved conflict regions" not in _middle_repair(unit)
    unit._composed_worktree_text = None
    fallback = _unresolved_section(_middle_repair(unit))
    # the 1-weave candidate (1 line over the 5-line block) shifts every
    # block BELOW the unit's own up by 4: 0-based 13..17 → 9..13. The
    # block ABOVE the unit's own does not move.
    assert "lines 2-6: unresolved conflict block" in fallback
    assert "lines 10-14: unresolved conflict block" in fallback


def test_the_engine_s_repair_prompt_reads_the_judged_file_on_the_unit():
    """Through the engine's own repair path, the prompt the model receives
    is the one built from the judged file."""
    client = FakeClient([
        '{"plan": "p", "resolved_text": "1-fixed\\n", "explanation": "e"}'])
    engine = ResolutionEngine(ModelConfig(samples=1), client=client)
    unit = _middle_unit(_three_block_worktree())
    unit._composed_worktree_text = "a\n0-weave\nb\n1-weave\nc\n2-weave\nd\n"
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="resolve_text_block.v6", resolved_text="1-weave\n")
    engine.propose(unit, ResolveContextBuilder().build(unit),
                   failures=_failures(), prev_candidate=cand)
    repairs = [m["content"] for c in client.calls for m in c["messages"]
               if "YOUR PREVIOUS ATTEMPT" in m["content"]]
    assert len(repairs) == 1
    assert "unresolved conflict regions" not in repairs[0]


def test_the_whole_file_repair_hands_the_prompt_the_file_the_gate_judged(tmp_path):
    """The orchestrator's side of it: the whole-file repair puts the
    composed buffer on the unit it seeds, for that one call. libuv-0013:
    both units resolved, the repair told the model a block was still open,
    and the model answered `suspected_validator_error: true` to an error
    inside its own snippet."""
    from types import SimpleNamespace

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.unit_outcomes import UnitOutcome

    worktree = _three_block_worktree()
    units = []
    for n, span in enumerate(((1, 5), (7, 11), (13, 17))):
        units.append(_middle_unit(worktree).model_copy(
            update={"unit_id": f"src/f.c:1:{n}", "marker_span": span}))
    weaves = [CandidateResolution(
        candidate_id=f"src/f.c:1:{n}:structural", unit_id=u.unit_id,
        model_name="structural", prompt_version="structural",
        resolved_text=f"{n}-weave\n", provenance="deterministic_structural")
        for n, u in enumerate(units)]
    accepted = list(zip(units, weaves))
    composed = "a\n0-weave\nb\n1-weave\nc\n2-weave\nd\n"
    repo = tmp_path / "r"
    repo.mkdir()
    from tests.conftest import git
    git(repo, "init", "-q", "-b", "main")
    orch = Orchestrator(Config(), repo=str(repo), resolution_engine=None)
    orch.verification = SimpleNamespace(verify_file=lambda *a, **k: SimpleNamespace(
        passed=False, hard_failures=[
            VerificationFailure(validator="syntax", severity="error",
                                message="still broken", detail={})]))
    handed: list = []

    def fake_resolve(unit, seed_failures=None, seed_candidate=None, **kw):
        handed.append((unit.unit_id, getattr(unit, "_composed_worktree_text", None)))
        # the prompt the model would receive, built as the engine builds it
        handed.append(build_repair_prompt(
            unit, ResolveContextBuilder().build(unit), seed_candidate,
            [f for f in (seed_failures or []) if f.validator != "splice_coherence"],
            attempt=0))
        return UnitOutcome(unit=unit, accepted=None)

    orch._resolve_unit = fake_resolve
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message="src/f.c:4:1: error: boom", detail={})
    orch._whole_file_repair(
        "src/f.c", accepted, worktree, [failure], deterministic_only=False)
    assert len(handed) == 2, "the model leg was not reached"
    seeded_unit, judged, prompt = handed[0][0], handed[0][1], handed[1]
    assert seeded_unit == "src/f.c:1:1"        # the failure sits on unit 1's line
    assert judged == composed
    assert "unresolved conflict regions" not in prompt
    # dropped after the call, on the seeded unit and on no other
    assert all(getattr(u, "_composed_worktree_text", None) is None for u in units)


def test_rr3_09_fuzzy_replace_own_indent_takes_over():
    """RR3-09 (HIGH, fails pre-fix): a fuzzy SEARCH/REPLACE whose search
    begins at a line's first non-whitespace token and whose replacement
    carries its own leading indentation produced DOUBLE indentation —
    the preserved original indent (text[:raw_start]) plus the replace's
    own. The fix aligns raw_start to the line start so the replacement's
    indent takes over."""
    # the exact-match path must NOT fire (the text has drifted spacing)
    text = "def f():\n    return  1\n"        # two spaces -> fuzzy
    edit = {"search": "return 1", "replace": "    return 2"}
    out, warns = apply_search_replace(text, [edit])
    assert out == "def f():\n    return 2\n", repr(out)
    assert not warns


def test_rr3_09_unindented_replace_keeps_original_indent():
    """CONTROL: a replacement WITHOUT its own indentation keeps the
    original line's indent (today's law — the original indent in
    text[:raw_start] is the replacement's)."""
    text = "def f():\n    return  1\n"
    edit = {"search": "return 1", "replace": "return 2"}
    out, _ = apply_search_replace(text, [edit])
    assert out == "def f():\n    return 2\n", repr(out)


def test_rr3_09_mid_line_span_not_aligned():
    """CONTROL: a span that begins MID-LINE (after a token, not the
    line's first) is never line-aligned — the double-indent hazard is
    specific to line-first spans, and mid-line alignment would eat
    preceding tokens."""
    # drifted spacing forces the FUZZY path (the review's catch: the
    # first cut's search appeared verbatim and pinned nothing)
    text = "x = calc(  1 ) + 2\n"
    edit = {"search": "calc( 1 )", "replace": "  calc(2)"}
    out, _ = apply_search_replace(text, [edit])
    # mid-line: no alignment — the line's own prefix survives and the
    # replace lands where the span was
    assert out == "x =   calc(2) + 2\n", repr(out)


def test_rr17_42_edit_spans_are_ordered_and_boundary_inserts_link():
    """RR17-42 DISPOSITIONED UNREACHABLE (REPORT-5, MEDIUM): the
    report premises an insertion edit carrying the empty span
    (line, line-1) — inverting the overlap arithmetic — but the sole
    CandidateEdit producer (edits_from_diffs) builds
    (j1+1, max(j1+1, j2)): ordered by construction (a pure insertion
    yields the one-line span (k, k), never (k, k-1)), and the
    blueprint's min/max is a no-op on every reachable input. The
    boundary case the report blames (a decorator inserted
    immediately before def render() 'severs attribution') links on
    the real flow: the structural extractor includes the decorator
    line in the entity's span, so the line-overlap test fires."""
    from capybase.repair_graph import (build_repair_graph,
                                       edits_from_diffs,
                                       EDGE_MODIFIED_BY)
    t = "def render():\n    return 1\n\ndef other():\n    return 2\n"
    c = "@decorator\ndef render():\n    return 1\n\ndef other():\n    return 2\n"
    edits = edits_from_diffs({"a.py": t}, {"a.py": c})
    assert [(e.span[0] <= e.span[1]) for e in edits] == [True]
    assert edits[0].span == (1, 1)          # ordered, never (1, 0)
    g = build_repair_graph(candidate_texts={"a.py": c},
                           target_texts={"a.py": t}, edits=edits)
    mod = [(e.src.key, e.dst.key)
           for e in g.edges_of(EDGE_MODIFIED_BY)]
    assert ("a.py:1-1", "render") in mod    # the boundary insert links

    # an interior pure insertion (between entities) is ordered too
    t2 = "def a():\n    return 1\n\ndef b():\n    return 2\n"
    c2 = "def a():\n    return 1\n\nimport os\n\ndef b():\n    return 2\n"
    e2 = edits_from_diffs({"a.py": t2}, {"a.py": c2})
    assert e2 and all(e.span[0] <= e.span[1] for e in e2)


def test_rr19_41_deletion_span_is_the_survivor_anchor():
    """RR19-41 REJECTED against pinned design (the RR17-42 pin two tests
    up freezes the (k, k) one-line span as the convention for empty
    candidate ranges — a deletion's j1 == j2 is the same arithmetic).
    The span's role is a CONTEXT ANCHOR for snippet extraction (±5
    lines around it; before/after carry the deleted content itself) —
    anchoring at the first surviving line AT the deletion point is the
    standard diff-context choice. THE INDEXERROR CLAIM IS REFUTED BY
    THE REPORT'S OWN WALKTHROUGH: the emptied-file case walks
    range(0, 0) — empty, no indexing ever occurs. And the blueprint's
    (j1, j1) is worse at the boundary it claims to fix: a file-head
    deletion (j1=0) names 1-based line 0 — a nonexistent line — and
    the consumer's (span-1) arithmetic yields (-1, -1)."""
    from capybase.repair_graph import edits_from_diffs
    # interior deletion: lines 2-4 of a 5-line target removed
    t = "\n".join(f"line{i}" for i in range(5))
    c = "line0\nline4\n"
    edits = edits_from_diffs({"u.py": t}, {"u.py": c})
    assert len(edits) == 1
    e = edits[0]
    assert e.span == (2, 2), e.span  # anchored at the survivor line
    assert e.before == "line1\nline2\nline3"
    assert e.after == ""
    # the emptied file: the report's IndexError shape — no edit crashes,
    # and the consumer's walk is empty, not indexing
    edits2 = edits_from_diffs({"u.py": t}, {"u.py": ""})
    assert edits2 and edits2[0].span == (1, 1)
    # the boundary the blueprint breaks: deletion at the file HEAD
    t3 = "a\nb\nc\n"
    c3 = "b\nc\n"
    e3 = edits_from_diffs({"u.py": t3}, {"u.py": c3})[0]
    assert e3.span[0] >= 1, e3.span  # never 1-based line 0


def test_repair_prompt_locates_error_line_inside_previous_attempt():
    """redis-history-0051: when a repair snippet spans dozens of lines
    (e.g. a 95-line table at file lines 704-798) and the compiler reports
    an error at file line 763, the repair prompt must tell the model the
    snippet's file-line span and quote the exact failing line — without
    mutating YOUR PREVIOUS ATTEMPT's heading or adding line prefixes that
    a model could echo into resolved_text. Foreign-file errors must not
    point into the snippet."""
    rows = [f'    {{"cmd{i}", cmd{i}Fn, 2, 0, NULL}},' for i in range(95)]
    rows[59] = '    {"badcmd", badFn, -4, 0},'  # file line 704 + 59 = 763
    table = "\n".join(rows) + "\n"
    unit = _unit()
    unit.path = "redis.c"
    unit.language = "c"
    unit.marker_span = (703, 797)  # 0-based -> file line 704
    cand = _candidate(text=table)
    fails = [
        VerificationFailure(
            validator="syntax", severity="error",
            message="redis.c:763:18: error: initialization from incompatible type",
        )
    ]
    prompt = build_repair_prompt(unit, _ctx(), cand, fails)
    assert "YOUR PREVIOUS ATTEMPT (needs fixing):" in prompt
    assert "704-798" in prompt
    assert "line 763" in prompt
    assert '{"badcmd", badFn, -4, 0},' in prompt.split("validator feedback")[1]

    # Foreign-file error at the same line number must NOT point into redis.c.
    foreign = [
        VerificationFailure(
            validator="syntax", severity="error",
            message="adlist.h:763:18: error: unknown member",
        )
    ]
    prompt_foreign = build_repair_prompt(unit, _ctx(), cand, foreign)
    assert "704-798" not in prompt_foreign
