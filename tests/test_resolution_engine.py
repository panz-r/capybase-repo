from capybase.adapters.llm_openai import LLMResponse, coerce_candidate_dict
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import (
    PROMPT_RESOLVE,
    ResolutionEngine,
    build_resolve_prompt,
    build_resolve_prompt_variants,
)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append({"messages": messages, "json_mode": json_mode})
        if not self.responses:
            raise RuntimeError("no more fake responses")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResponse(text=r)


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    return 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 2"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 3"),
        original_worktree_text="def f():\n<<<<<<< H\n    return 2\n=======\n    return 3\n>>>>>>> b\n",
        marker_span=(1, 5),
    )


def test_propose_parses_json():
    payload = '{"resolved_text": "    return 5", "self_reported_confidence": 0.9, "explanation": "sum"}'
    engine = ResolutionEngine(_cfg(), client=FakeClient([payload]))
    cands = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))
    assert len(cands) == 1
    c = cands[0]
    assert c.resolved_text == "    return 5"
    assert c.self_reported_confidence == 0.9
    assert c.prompt_version == PROMPT_RESOLVE
    assert c.parse_warnings == []


def test_propose_handles_bad_json():
    engine = ResolutionEngine(_cfg(), client=FakeClient(["not json at all"]))
    cands = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))
    assert cands[0].needs_human is True
    assert cands[0].parse_warnings


def test_propose_handles_request_error():
    """A transport error (HTTP 400, connection refused, RuntimeError) is an
    infrastructure failure, NOT a model decision. It must NOT set needs_human —
    that misclassifies a prompt-size/endpoint failure as a model refusal.
    Surfaced in the C live-eval (sqlite-history-0005): a 148KB prompt hit HTTP
    400, classified as needs_human instead of a transport error."""
    engine = ResolutionEngine(_cfg(), client=FakeClient([RuntimeError("boom")]))
    cands = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))
    assert cands[0].needs_human is False  # transport error, not a model refusal
    assert cands[0].failure_kind == "request_failed"


def test_retry_prompt_uses_failures():
    from capybase.conflict_model import VerificationFailure

    engine = ResolutionEngine(
        _cfg(), client=FakeClient(['{"resolved_text": "    return 9"}'])
    )
    failures = [VerificationFailure(validator="no_conflict_markers", message="leaked")]
    cands = engine.propose(
        _unit(), ResolveContextBuilder().build(_unit()), failures=failures
    )
    assert cands[0].prompt_version == "cegis_retry.v6"


def test_resolve_prompt_contains_sides():
    u = _unit()
    prompt = build_resolve_prompt(u, ResolveContextBuilder().build(u))
    assert "CURRENT_UPSTREAM_SIDE" in prompt
    assert "REPLAYED_COMMIT_SIDE" in prompt
    assert "BASE" in prompt


# --- modify/delete disambiguation in the prompt ( "silent loss of intent") ---


def _modify_delete_unit():
    """A unit whose upstream side DELETED the block (the edit_file.rs shape).

    Carries the merge_direction metadata the extractor stamps, so the prompt
    builder can surface the disambiguation the model needs to accept a deletion
    instead of bailing with needs_human on an 'absent' side.
    """
    base = "    #[test]\n    fn brace_balance_passes() {\n        assert!(true);\n    }\n"
    u = ConflictUnit(
        session_id="s", step_index=1, path="edit_file.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),  # deleted
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=base),  # kept
        original_worktree_text="",
        marker_span=(0, 0),
        structural_metadata={
            "merge_direction": {
                "kind": "modify_delete",
                "current": "deleted",
                "replayed": "unchanged",
                "summary": "modify/delete: CURRENT_UPSTREAM_SIDE DELETED this block; "
                           "REPLAYED_COMMIT_SIDE kept/changed it",
                "deleting_side": "current",
            }
        },
    )
    return u


def test_resolve_prompt_surfaces_modify_delete_disambiguation():
    """The prompt must tell the model the empty current side is a DELIBERATE
    DELETION — otherwise it reads the side as merely 'absent' and bails with
    needs_human instead of accepting the deletion (the loop we hit on the real
    edit_file.rs conflict)."""
    u = _modify_delete_unit()
    prompt = build_resolve_prompt(u, ResolveContextBuilder().build(u))
    assert "CURRENT_UPSTREAM_SIDE DELETED this block" in prompt
    # The intent annotation precedes the raw sides so the model reads the
    # conflict shape before the (empty) current side body.
    intent_idx = prompt.find("DELETED this block")
    sides_idx = prompt.find("CURRENT_UPSTREAM_SIDE body")
    assert 0 < intent_idx < sides_idx


def test_resolve_prompt_has_no_intent_block_when_unclassified():
    """An un-enriched unit (no merge_direction metadata) renders no intent block
    — the prompt is unchanged for the common case."""
    u = _unit()  # no structural_metadata["merge_direction"]
    prompt = build_resolve_prompt(u, ResolveContextBuilder().build(u))
    assert "Conflict shape" not in prompt


# --- prompt-variant generation (Code Roulette robustness) ---


def test_variants_baseline_equals_resolve_prompt_byte_for_byte():
    """Variant 0 (the baseline suffix) must be byte-identical to
    build_resolve_prompt — the refactor to parts must not change the canonical
    prompt at all."""
    u = _unit()
    ctx = ResolveContextBuilder().build(u)
    baseline = build_resolve_prompt(u, ctx)
    variants = build_resolve_prompt_variants(u, ctx, k=3)
    v0_text, v0_suffix = variants[0]
    assert v0_suffix == ""
    assert v0_text == baseline


def test_variants_count_and_clamp():
    """Returns up to k variants; k clamps to at least 1."""
    u = _unit()
    ctx = ResolveContextBuilder().build(u)
    assert len(build_resolve_prompt_variants(u, ctx, k=3)) == 3
    assert len(build_resolve_prompt_variants(u, ctx, k=2)) == 2
    assert len(build_resolve_prompt_variants(u, ctx, k=1)) == 1
    # k=0 still yields the baseline (clamped to >= 1).
    assert len(build_resolve_prompt_variants(u, ctx, k=0)) == 1


def test_variants_carry_identical_contract_and_sides():
    """Every variant must contain the exact same three sides and the full JSON
    contract block + CRITICAL rules — only ordering/framing differs, so the
    spliced-output semantics are invariant across phrasings."""
    u = _unit()
    ctx = ResolveContextBuilder().build(u)
    variants = build_resolve_prompt_variants(u, ctx, k=3)
    texts = [t for t, _ in variants]
    # The conflict sides appear verbatim in every variant.
    for t in texts:
        assert "    return 2" in t  # current side
        assert "    return 3" in t  # replayed side
        assert "def f():\n    return 1" in t  # base side
        # The JSON contract keys + CRITICAL rules are present in every variant.
        assert '"resolved_text": "<merged replacement text>"' in t
        assert "CRITICAL rules:" in t
        assert "PRESERVE leading indentation" in t


def test_variants_are_mutually_distinct():
    """The phrasings must differ from one another (else there is no diversity
    to exploit)."""
    u = _unit()
    ctx = ResolveContextBuilder().build(u)
    variants = build_resolve_prompt_variants(u, ctx, k=3)
    texts = [t for t, _ in variants]
    assert len(set(texts)) == 3
    # v1 puts the contract before the data; v2 prepends the minimal-diff steer.
    assert texts[1].index('"resolved_text"') < texts[1].index("CURRENT_UPSTREAM_SIDE body")
    assert "smallest change that merges both intents" in texts[2]
    assert "smallest change that merges both intents" not in texts[0]


def test_variants_and_outline_follow_the_profile_composition():
    """Under a non-default instruction position the baseline variant and the
    outline prompt must compose through the same composer as
    build_resolve_prompt: a variant comparison holds the composition fixed
    so only the phrasing differs. Hand-concatenating the BOTTOM ordering
    shipped the data before the contract the baseline puts ahead of it —
    an order difference read as a phrasing one."""
    import capybase.prompt_profile as pp
    from capybase.resolution_engine import build_outline_resolve_prompt
    base = pp.active_profile()
    u = _unit()
    ctx = ResolveContextBuilder().build(u)
    try:
        pp.set_active_profile(pp.PromptProfile(
            instruction_position=pp.InstructionPosition.TOP_HEAVY))
        baseline = build_resolve_prompt(u, ctx)
        v0_text, v0_suffix = build_resolve_prompt_variants(u, ctx, k=3)[0]
        assert v0_suffix == ""
        assert v0_text == baseline  # the baseline variant IS the baseline
        assert "--- DATA PAYLOAD ---" in v0_text
        outline_prompt, tag = build_outline_resolve_prompt(
            u, ctx, profile=pp.PromptProfile(
                instruction_position=pp.InstructionPosition.TOP_HEAVY,
                outline=pp.OutlineMode.V1))
        # the profile's own tag: the outline axis is one of its axes
        assert tag == "#top+outline-v1"
        # the contract precedes the data, as TOP_HEAVY composes it
        assert outline_prompt.index("Escape newlines as") < \
            outline_prompt.index("CURRENT_UPSTREAM_SIDE body")
    finally:
        pp.set_active_profile(base)


# --- diff3-refined sides (Step 1 wiring): prefer the minimized window ---


def _unit_with_refined():
    """A unit whose worktree markers are wider than the diff3-minimized sides."""
    u = _unit()
    # Simulate diff3 finding tighter boundaries than the raw marker sides.
    # The marker is embedded as a CODE identifier (not a comment) so it survives
    # deferred-comment masking — the test verifies refined-sides wiring, not the
    # masker (covered separately in test_comment_masking_wired.py).
    u.structural_metadata["diff3_refined"] = {
        "current": "    return REFINED_CURRENT",
        "base": "def f():\n    return REFINED_BASE",
        "replayed": "    return REFINED_REPLAYED",
    }
    return u


def test_resolve_prompt_uses_refined_sides_when_present():
    u = _unit_with_refined()
    prompt = build_resolve_prompt(u, ResolveContextBuilder().build(u))
    # The refined (minimal) side texts appear in the conflict-side sections,
    # NOT the raw marker sides. (The surrounding-context window still shows the
    # original worktree text — that is correct and separate from the sides.)
    assert "REFINED_CURRENT" in prompt
    assert "REFINED_BASE" in prompt
    assert "REFINED_REPLAYED" in prompt
    # The refined sides replace the raw sides in the dedicated side sections:
    # the BASE section must carry the refined-base marker, not just raw base.
    assert prompt.count("REFINED_BASE") >= 1


def test_intent_prompt_uses_refined_sides():
    from capybase.resolution_engine import build_intent_prompt

    u = _unit_with_refined()
    prompt = build_intent_prompt(u, ResolveContextBuilder().build(u))
    assert "REFINED_CURRENT" in prompt
    assert "REFINED_REPLAYED" in prompt
    assert "REFINED_BASE" in prompt


def test_code_prompt_uses_refined_sides():
    from capybase.resolution_engine import build_code_prompt

    u = _unit_with_refined()
    prompt = build_code_prompt(u, ResolveContextBuilder().build(u), {"current_side_intent": [], "replayed_commit_intent": []})
    assert "REFINED_CURRENT" in prompt
    assert "REFINED_REPLAYED" in prompt


def test_resolve_prompt_falls_back_to_raw_sides_without_refinement():
    # No diff3_refined in metadata → raw sides used (the common path).
    u = _unit()
    assert u.refined_sides is None
    prompt = build_resolve_prompt(u, ResolveContextBuilder().build(u))
    assert "    return 2" in prompt
    assert "    return 3" in prompt


def test_refined_sides_property_reads_metadata():
    u = _unit_with_refined()
    sides = u.refined_sides
    assert sides is not None
    assert sides == (
        "    return REFINED_CURRENT",
        "def f():\n    return REFINED_BASE",
        "    return REFINED_REPLAYED",
    )


def test_refined_sides_property_none_when_absent():
    u = _unit()
    assert u.refined_sides is None


def _cfg():
    from capybase.config import ModelConfig

    return ModelConfig(base_url="http://x/v1", model="m", samples=1)


# --- failure_kind + truncation detection ---


class MetaClient:
    """Returns LLMResponses with controllable raw metadata (finish_reason)."""

    def __init__(self, responses):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_truncated_finish_length_marks_truncated():
    from capybase.adapters.llm_openai import LLMResponse

    # raw carries finish_reason=length in _accumulated (streaming shape)
    resp = LLMResponse(text="<think>ramble...</think>", raw={"_accumulated": {"finish_reason": "length"}})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == "truncated"
    assert cand.needs_human is True


def test_a_cut_under_the_servers_cap_or_a_filter_marks_truncated():
    """The adapter passes a server's finish_reason through verbatim. A
    reply cut with the server's own cap (max_tokens) or a content filter
    was never classed truncated at the seat that decides: no salvage ran
    and no retry armed for a cut reply."""
    from capybase.adapters.llm_openai import LLMResponse

    for finish in ("max_tokens", "content_filter"):
        resp = LLMResponse(text="<think>ramble...</think>",
                           raw={"_accumulated": {"finish_reason": finish}})
        engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
        cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
        assert cand.failure_kind == "truncated", finish
        assert cand.needs_human is True, finish


def test_request_error_marks_request_failed():
    engine = ResolutionEngine(_cfg(), client=MetaClient([RuntimeError("timeout")]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == "request_failed"


def test_parse_failure_marks_parse_failed():
    from capybase.adapters.llm_openai import LLMResponse

    resp = LLMResponse(text="not json at all", raw={"choices": [{"finish_reason": "stop"}]})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == "parse_failed"


def test_model_says_needs_human_marks_model_refusal():
    from capybase.adapters.llm_openai import LLMResponse

    payload = '{"resolved_text": "x", "needs_human": true}'
    resp = LLMResponse(text=payload, raw={"choices": [{"finish_reason": "stop"}]})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == "model_refusal"
    assert cand.needs_human is True


def test_well_formed_has_no_failure_kind():
    from capybase.adapters.llm_openai import LLMResponse

    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    resp = LLMResponse(text=payload, raw={"choices": [{"finish_reason": "stop"}]})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == ""
    assert cand.needs_human is False


def test_candidate_carries_token_entropy_from_response():
    """TECP: the model-side uncertainty signal on the LLMResponse
    is surfaced onto the candidate so the calibration seam can learn from it."""
    from capybase.adapters.llm_openai import LLMResponse

    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    resp = LLMResponse(
        text=payload,
        raw={"choices": [{"finish_reason": "stop"}]},
        mean_token_entropy=0.73,
    )
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == ""
    assert cand.mean_token_entropy == 0.73


def test_candidate_entropy_none_when_response_had_none():
    """A response with no entropy (capture off, or server omitted logprobs)
    yields a candidate with mean_token_entropy=None, not 0.0."""
    from capybase.adapters.llm_openai import LLMResponse

    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    resp = LLMResponse(text=payload, raw={"choices": [{"finish_reason": "stop"}]})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.mean_token_entropy is None


def test_empty_body_with_finish_length_is_empty_not_truncated():
    """sqlite-0092 (EXTEND-78): a ZERO-BODY response with
    finish_reason=length classified as 'truncated' — sending it down the
    max_tokens retry path and, at tok_est >= 1500, blocking the C7'
    empty fast-fail. Four empty attempts later the case escalated with
    a sim=1.00 merge. Empty is empty regardless of finish reason: the
    single-side fallback engages."""
    from capybase.adapters.llm_openai import LLMResponse

    resp = LLMResponse(text="", raw={"_accumulated": {"finish_reason": "length"}})
    engine = ResolutionEngine(_cfg(), client=MetaClient([resp]))
    cand = engine.propose(_unit(), ResolveContextBuilder().build(_unit()))[0]
    assert cand.failure_kind == "empty"


def test_rr14_12_list_marker_span_does_not_crash_intent_cache():
    """RR14-12 (fails pre-fix with TypeError): a ConflictUnit
    deserialized from JSON can carry marker_span as a LIST — the
    commit-intent cache key (oid, path, marker_span) raised
    unhashable type 'list' and took the whole context builder down
    (the surrounding blocks are advisory-guarded; this one was not).
    The span is coerced to its typed tuple form once, for the key AND
    the hunks call — so list- and tuple-spanned units also share one
    cache entry."""
    from capybase.context_builder import ResolveContextBuilder
    from types import SimpleNamespace as NS
    import capybase.history as H

    calls = []
    def fake_hunks(git, oid, parent, path, span, replayed_text="",
                   base_text=""):
        calls.append(span)
        return "HUNKS"
    orig = H.nonconflicting_commit_hunks
    H.nonconflicting_commit_hunks = fake_hunks
    try:
        b = ResolveContextBuilder.__new__(ResolveContextBuilder)
        b.commit_intent_enabled = True
        b._commit_intent_cache = {}
        b.history_service = NS(
            _plan=NS(source_commits=[NS(oid="O1", parent_oid="P1")]),
            _git=object())
        unit = NS(structural_metadata={"replayed_commit_oid": "O1"},
                  path="src/x.rs", marker_span=[12, 28],
                  replayed=NS(text="fn f() {}\n"))
        assert b._build_commit_intent_block(unit) == "HUNKS"
        assert calls and isinstance(calls[0], tuple)
        # control: a tuple-spanned unit shares the same cache entry
        unit2 = NS(structural_metadata={"replayed_commit_oid": "O1"},
                   path="src/x.rs", marker_span=(12, 28),
                   replayed=NS(text="fn f() {}\n"))
        b._build_commit_intent_block(unit2)
        assert len(b._commit_intent_cache) == 1
    finally:
        H.nonconflicting_commit_hunks = orig


def test_rr14_32_llm_candidates_reembed_in_refined_placement():
    """RR14-32 (fails pre-fix): the LLM prompt carries the
    diff3-NARROWED sides, but the candidate's resolved_text was
    stored RAW — spliced over the FULL marker_span it dropped every
    stripped common flank line (redis-0049's assembly line loss
    class). The S30-161a re-embed contract existed only on the
    deterministic path (structural_resolver's wrapper); the LLM seat
    now wraps at candidate creation, mirroring the deterministic law
    exactly (including the RR3-12 trailing-"" pop)."""
    from types import SimpleNamespace as NS
    import json
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng.config = NS(model="m")
    unit = NS(unit_id="u1", structural_metadata={
        "refined_placement": {"prefix": ["ctx_a();", "ctx_b();"],
                              "suffix": ["tail_x();"]}})
    resp = NS(text=json.dumps({"resolved_text": "merged_core();",
                               "explanation": "e"}),
              finish_reason="stop", raw={}, mean_token_entropy=0.0)
    cand = eng._candidate_from_response(unit, "v1", resp)
    assert cand.resolved_text == ("ctx_a();\nctx_b();\nmerged_core();\n"
                                  "tail_x();")
    # the RR3-12 trailing-"" law: no spurious blank before the suffix
    resp2 = NS(text=json.dumps({"resolved_text": "core();\n",
                                "explanation": "e"}),
               finish_reason="stop", raw={}, mean_token_entropy=0.0)
    unit2 = NS(unit_id="u2", structural_metadata={
        "refined_placement": {"prefix": ["a();"], "suffix": ["z();"]}})
    assert eng._candidate_from_response(unit2, "v1", resp2).resolved_text \
        == "a();\ncore();\nz();"
    # control: refinement without placement — nothing was stripped,
    # the raw answer is width-safe and stays raw
    unit3 = NS(unit_id="u3", structural_metadata={})
    assert eng._candidate_from_response(unit3, "v1", resp).resolved_text \
        == "merged_core();"
