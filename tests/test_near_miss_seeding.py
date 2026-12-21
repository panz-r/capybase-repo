"""Near-miss seeding (S28-128): a validation-REJECTED deterministic draft
(structural resolver / SBCR) seeds the model's FIRST resolution instead of
being discarded — CEGIS starting one stage earlier, at zero extra model
calls. Default OFF pending the paired targeted evaluation.



The contract under test (review-shaped):
  - EPHEMERAL: the seed appears only while no usable LLM candidate exists;
    once the model has produced its own candidate, retries carry the LLM
    candidate + its failure, not the deterministic draft.
  - Budget: all-or-nothing, never compacted, dropped BEFORE obligations
    (known requirements beat known-wrong information).
  - Journal split: near_miss_stashed (available) vs near_miss_used (the
    post-budget prompt actually carried it — #nm in the version).
  - Lifetime: the stash belongs to one unit instance; the deferred-core
    child never inherits it.
"""

from __future__ import annotations

import json

import pytest



@pytest.fixture(autouse=True)
def _no_patch_map(monkeypatch):
    # P21's coarse kill switch: the whole patch-map layer (shadow
    # passes + the rescue) is default-ON; THIS suite tests the
    # near-miss seeding flow (the layer's designated fall-through), so
    # it runs with the layer off.
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")

from capybase.conflict_model import (
    ContextBundle,
    CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure,
)
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import (
    PROMPT_REPAIR, PROMPT_RESOLVE, PROMPT_RETRY, ResolutionEngine,
    _NM_MARKER, _fit_to_budget, _near_miss_block, build_code_prompt,
    build_intent_prompt,
)
from capybase.config import Config, ModelConfig
from capybase.conflict_model import TokenBudget


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _unit(with_stash: bool = True) -> ConflictUnit:
    worktree = (
        "def f():\n<<<<<<< H\n    return 0\n=======\n    return 9\n>>>>>>> b\n"
    )
    u = ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )
    if with_stash:
        u.structural_metadata["_deterministic_near_miss"] = {
            "mechanism": "sbcr",
            "text": "def f():\n    return (0, 9)\n",
            "failures": ["- [syntax] normalize() now requires mode"],
            "sha8": "deadbeef",
            "step": 1,
        }
    return u


def _ctx() -> ContextBundle:
    return ResolveContextBuilder().build(_unit())


def _engine() -> ResolutionEngine:
    return ResolutionEngine(ModelConfig())


def _cand(text: str = "def f():\n    return 42\n") -> CandidateResolution:
    return CandidateResolution(
        candidate_id="c1", unit_id="u", model_name="fake",
        resolved_text=text, explanation="m",
        prompt_version=PROMPT_RESOLVE,
    )


def _failure(msg: str = "syntax broken") -> VerificationFailure:
    return VerificationFailure(
        validator="syntax", severity="error", message=msg)


# ---------------------------------------------------------------------------
# 1+7. Fresh resolve contains the seed; no stash → byte-identical shape
# ---------------------------------------------------------------------------


def test_fresh_resolve_contains_seed():
    prompt, pv, trims = _engine().build_attempt_prompt(_unit(), _ctx())
    assert _NM_MARKER in prompt
    assert "def f():\n    return (0, 9)" in prompt  # draft verbatim
    assert "normalize() now requires mode" in prompt  # diagnostic
    assert "Do not" in prompt and "resubmit" in prompt
    assert pv.startswith(PROMPT_RESOLVE + "#nm"), pv
    assert not [t for t in trims if t["section"] == "near_miss"]


def test_no_stash_prompt_and_version_unchanged():
    prompt, pv, trims = _engine().build_attempt_prompt(_unit(False), _ctx())
    assert _NM_MARKER not in prompt
    assert pv == PROMPT_RESOLVE, pv
    assert trims == []


# ---------------------------------------------------------------------------
# 2. Ephemeral: retries carry the LLM candidate, not the seed
# ---------------------------------------------------------------------------


def test_retry_after_usable_llm_candidate_excludes_seed():
    """failures + a prev_candidate WITH text → the REPAIR prompt (hand-rolled,
    no parts) — the deterministic draft must not appear anywhere."""
    prompt, pv, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=_cand())
    assert _NM_MARKER not in prompt
    assert "def f():\n    return 42" in prompt  # the LLM candidate IS shown
    assert pv.startswith(PROMPT_REPAIR), pv


def test_failures_only_retry_keeps_seed():
    """A retry with NO usable prev candidate (unparsable/empty response)
    may still start from the deterministic seed."""
    empty_prev = _cand("")
    prompt, pv, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=empty_prev)
    assert _NM_MARKER in prompt
    assert pv.startswith(PROMPT_RETRY + "#nm"), pv


# ---------------------------------------------------------------------------
# 3. Recovery: seed only while no usable LLM candidate exists
# ---------------------------------------------------------------------------


def test_recovery_before_usable_candidate_keeps_seed():
    prompt, pv, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], pending_recovery=True)
    assert _NM_MARKER in prompt
    assert pv == "cegis_recovery.v1#nm", pv


def test_recovery_after_usable_candidate_drops_seed():
    engine = _engine()
    # no client → a request_failed candidate; the prompt RULE is what
    # matters — inspect it via the dispatch directly.
    engine.propose_recovery(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=_cand())
    prompt, pv, _ = engine.build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=_cand(),
        pending_recovery=True)
    assert _NM_MARKER not in prompt
    assert pv == "cegis_recovery.v1", pv


# ---------------------------------------------------------------------------
# 4+5. Budget: all-or-nothing; trims record the drop; obligations outlive it
# ---------------------------------------------------------------------------


def test_budget_drop_is_all_or_nothing_and_versioned_away():
    # A draft far larger than the augmentation budget: dropped wholesale
    # (never truncated), recorded in trims, and the #nm suffix goes with it.
    u = _unit()
    u.structural_metadata["_deterministic_near_miss"]["text"] = "x = 1\n" * 500
    engine = ResolutionEngine(ModelConfig(
        context_window=1200, completion_reserve=100))
    prompt, pv, trims = engine.build_attempt_prompt(u, _ctx())
    assert _NM_MARKER not in prompt
    assert "x = 1" * 3 not in prompt
    assert pv == PROMPT_RESOLVE, pv
    assert any(t["section"] == "near_miss" for t in trims)


def test_surviving_seed_is_verbatim_not_compacted():
    # A window that fits the draft: comments in the draft survive intact
    # (compaction must never touch it).
    u = _unit()
    u.structural_metadata["_deterministic_near_miss"]["text"] = (
        "def f():\n    # keep me verbatim\n    return (0, 9)\n")
    engine = ResolutionEngine(ModelConfig(
        context_window=8192, completion_reserve=1024))
    prompt, _, trims = engine.build_attempt_prompt(u, _ctx())
    assert "# keep me verbatim" in prompt
    assert not [t for t in trims if t["section"] == "near_miss"]


def test_obligations_outlive_the_near_miss_in_trim_order():
    """Drop cascade: ... structural_anchor -> NEAR_MISS -> obligations last.
    A budget that cannot hold both keeps obligations and drops the draft."""
    draft = "x = 1\n" * 60       # ~120 tokens
    obligations = "OBLIGATION-MARKER " * 20   # ~120 tokens
    # available_for_augmentation ~200 tokens: fits obligations (120) but
    # not obligations + draft (240) -> the draft drops, obligations stay.
    result = _fit_to_budget(
        budget=TokenBudget(total=100000, reserved_for_completion=99786),
        intro="i", contract="c", rules="r", sides_text="sides",
        structural_anchor="", siblings_block="", deps="",
        few_shot="", primary_text="", unit=_unit(False),
        history="", obligations=obligations, near_miss_block=draft,
    )
    (_a, _s, _d, _f, _p, _h, obls_t, _intent, nm_t, trims, _sk) = result
    assert obls_t != "" and "OBLIGATION-MARKER" in obls_t
    assert nm_t == ""
    assert any(t["section"] == "near_miss" for t in trims)
    assert not any(t["section"] == "obligations" for t in trims)


def test_the_reported_trims_describe_the_prompt_that_was_built():
    """A fresh resolve that arrives with a candidate of the model's own
    takes no seed, and the prompt is built without one. The trim list
    was derived a second time for a prompt that would have taken the
    seed: under a tight budget it reported the seed's draft as dropped,
    a drop the built prompt never made, and judged every other section
    against a budget the draft had eaten into."""
    u = _unit()
    u.structural_metadata["_deterministic_near_miss"]["text"] = "x = 1\n" * 500
    engine = ResolutionEngine(ModelConfig(
        context_window=1200, completion_reserve=100))
    prompt, pv, trims = engine.build_attempt_prompt(
        u, _ctx(), prev_candidate=_cand())
    assert _NM_MARKER not in prompt and "#nm" not in pv
    assert not [t for t in trims if t["section"] == "near_miss"]
    # control: the same budget with no candidate of the model's own
    # does take the seed, and its drop is reported
    _prompt2, _pv2, trims2 = engine.build_attempt_prompt(u, _ctx())
    assert any(t["section"] == "near_miss" for t in trims2)


# ---------------------------------------------------------------------------
# 6+8. Orchestrator: flag off = nothing; flag on = stashed + used
# ---------------------------------------------------------------------------


def _seeded_run(repo, monkeypatch):
    """Drive a real conflict where the structural candidate is REJECTED by a
    monkeypatched validator, so the unit falls through to the LLM seeded."""
    from capybase.orchestrator import Orchestrator
    from capybase.verification import VerificationResult
    from tests.conftest import git

    class PromptCaptureClient:
        def __init__(self):
            self.prompts: list[str] = []

        def complete(self, messages, **kw):
            self.prompts.append(
                messages[-1]["content"] if isinstance(messages[-1], dict)
                else str(messages[-1]))
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(
                text=json.dumps({"resolved_text": "a = 10\nb = 20",
                                 "explanation": "m"}),
                raw={"_accumulated": {"finish_reason": "stop"}})

    # ADJACENT-line edits (lines 1 and 2): git conflicts the pair, and the
    # structural resolver's disjoint-edit rule PROPOSES a candidate — which
    # the monkeypatched validator then rejects.
    (repo / "app.py").write_text("a = 1\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 20\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat: b=20")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 10\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main: a=10")
    git(repo, "checkout", "-q", "feat")

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # Keep the fall-through focused: SBCR declines this modification-shaped
    # conflict anyway; portfolio off for determinism.
    cfg.future.enable_source_portfolio = False
    client = PromptCaptureClient()
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)

    real_verify = orch.verification.verify

    def rejecting_verify(unit, cand, *a, **kw):
        if (cand.provenance or "").startswith("deterministic_structural"):
            return VerificationResult(
                candidate_id=cand.candidate_id, unit_id=unit.unit_id,
                passed=False,
                hard_failures=[VerificationFailure(
                    validator="syntax", severity="error",
                    message="normalize() now requires mode")],
                warnings=[], features={})
        return real_verify(unit, cand, *a, **kw)

    monkeypatch.setattr(orch.verification, "verify", rejecting_verify)
    result = orch.rebase("main")
    events = {}
    for line in orch.paths.journal.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            d = json.loads(line)
            events.setdefault(d["event_type"], []).append(d.get("payload", {}))
    return result, client, events


def test_flag_on_stashes_and_uses_and_seeds_first_prompt(repo, monkeypatch):
    result, client, events = _seeded_run(repo, monkeypatch)
    assert not result.escalated, result.reason
    assert "near_miss_stashed" in events
    assert events["near_miss_stashed"][0]["mechanism"] == "structural"
    assert events["near_miss_stashed"][0]["draft_sha8"]
    assert "near_miss_used" in events, (
        "the post-budget first prompt carried the seed — must be journaled")
    assert events["near_miss_used"][0]["mechanism"] == "structural"
    assert any(_NM_MARKER in p for p in client.prompts), (
        "the model must have SEEN the rejected draft + diagnostic")
    assert any("normalize() now requires mode" in p for p in client.prompts)
def test_deterministic_accept_never_uses_seed(repo):
    """With the real validator (the structural candidate PASSES), the unit
    never reaches the LLM: no stash, no use event, zero model calls — even
    with the flag on."""
    from capybase.orchestrator import Orchestrator
    from tests.conftest import git

    class NoCallClient:
        calls = 0

        def complete(self, *a, **kw):
            raise AssertionError("LLM must not be called")

    (repo / "app.py").write_text("a = 1\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 20\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat: b=20")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 10\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main: a=10")
    git(repo, "checkout", "-q", "feat")

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    engine = ResolutionEngine(cfg.model, client=NoCallClient())
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    result = orch.rebase("main")
    assert not result.escalated, result.reason
    body = orch.paths.journal.read_text(encoding="utf-8")
    assert "near_miss_stashed" not in body
    assert "near_miss_used" not in body


# ---------------------------------------------------------------------------
# 9. Last cascade rung wins (deliberate policy, recorded)
# ---------------------------------------------------------------------------


def test_last_cascade_rung_wins(repo):
    from capybase.orchestrator import Orchestrator
    from capybase.verification import VerificationResult

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None,
                        out=lambda *_a, **_k: None)
    unit = _unit(False)
    vfail = VerificationResult(
        candidate_id="x", unit_id=unit.unit_id, passed=False,
        hard_failures=[_failure("m1")], warnings=[], features={})
    orch._stash_near_miss(unit, "structural", _cand("draft A\n"), vfail)
    orch._stash_near_miss(unit, "sbcr", _cand("draft B\n"), vfail)
    stash = unit.structural_metadata["_deterministic_near_miss"]
    assert stash["mechanism"] == "sbcr" and stash["text"] == "draft B\n"
    events = [json.loads(l)["payload"]
              for l in orch.paths.journal.read_text(encoding="utf-8").splitlines()
              if l.strip() and json.loads(l)["event_type"] == "near_miss_stashed"]
    assert events[0]["overwrote_previous"] is False
    assert events[1]["overwrote_previous"] is True
    assert events[1]["mechanism"] == "sbcr"


# ---------------------------------------------------------------------------
# 10. Lifetime: the deferred-core child never inherits the parent's draft
# ---------------------------------------------------------------------------


def test_deferred_core_child_does_not_inherit_stash():
    """RR43-32 (RF-887): the stash belongs to the exact unit instance.
    The old test popped the key ITSELF (re-implementing the production
    strip at orchestrator.py's core_meta build) — deleting the strip
    left the suite green. This drive runs the REAL
    _resolve_deferred_core on a stashed parent (with _resolve_unit
    captured) and asserts the child the pipeline actually resolved
    carries no stash — the child would otherwise render the parent's
    whole-unit draft as its own near-miss block."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    captured: list = []
    orch = Orchestrator.__new__(Orchestrator)

    def _fake_resolve_unit(child):
        captured.append(child)
        return NS(accepted=NS(resolved_text="    return 7"))

    orch._resolve_unit = _fake_resolve_unit
    parent = _unit(True)                      # carries the stash
    cand = NS(resolved_text=(
        "def f():\n    return 0\n    return 9\n"))
    out = orch._resolve_deferred_core(
        parent, cand, core_base="    pass",
        core_cur="    return 0", core_rep="    return 9")
    assert out is not None                    # the splice happened
    assert captured, "the child unit reached _resolve_unit"
    child = captured[0]
    assert "_deterministic_near_miss" not in (
        child.structural_metadata or {}), (
        "the production strip must remove the parent's stash")
    # and the engine renders nothing for the stripped child
    assert _near_miss_block(child) == ""


# ---------------------------------------------------------------------------
# Scope pins: two-pass prompts do not receive the seed; pv composition
# ---------------------------------------------------------------------------


def test_two_pass_prompts_do_not_receive_seed():
    """Scope pin: the hand-rolled intent/code prompts exclude the seed
    (extending them is a deliberate follow-up, evidence-gated)."""
    u = _unit(True)
    assert _NM_MARKER not in build_intent_prompt(u, _ctx())
    assert _NM_MARKER not in build_code_prompt(u, _ctx(), {"cur": [], "rep": []})


def test_nm_suffix_composes_with_profile_tag():
    from capybase.prompt_profile import (
        PromptProfile, set_active_profile, OutputLayout,
    )
    try:
        set_active_profile(PromptProfile(output_layout=OutputLayout.MARKDOWN_CODE))
        prompt, pv, _ = _engine().build_attempt_prompt(_unit(), _ctx())
        assert _NM_MARKER in prompt
        assert "#nm#" in pv and pv.startswith(PROMPT_RESOLVE), pv
    finally:
        from capybase.prompt_profile import set_active_profile
        set_active_profile(None)


def test_fresh_dispatch_with_usable_prev_excludes_seed():
    """Rule completeness pin: propose(failures=None, prev_candidate=<with
    text>) falls to the FRESH branch of the dispatch — the seed must still
    be excluded (the ephemeral rule is about candidate existence, not about
    which prompt class runs). Latent gap caught in review: the fresh path
    originally defaulted near_miss=True unconditionally."""
    prompt, pv, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), prev_candidate=_cand())
    assert _NM_MARKER not in prompt
    assert pv == PROMPT_RESOLVE, pv


def test_two_pass_engine_draws_wide_when_asked():
    """Engine API pin: propose_two_pass(n_samples=3) draws 3 code candidates
    over ONE intent call (the consensus batch exception needs the full set;
    the intent map is reused)."""
    from tests.test_two_pass import ScriptedClient
    engine = _engine()
    client = ScriptedClient([
        '{"current_side_intent": ["return 0"], "replayed_commit_intent": ["return 9"]}',
        '{"resolved_text": "    return 0"}',
        '{"resolved_text": "    return 0"}',
        '{"resolved_text": "    return 0"}',
    ])
    engine.client = client
    cands = engine.propose_two_pass(_unit(), _ctx(), n_samples=3)
    assert len(cands) == 3
    # calls records the completion kwargs; the first call is the intent pass
    # (1 intent + 3 code = 4 requests).
    assert len(client.calls) == 4, (
        f"expected 1 intent + 3 code requests, got {len(client.calls)}")


def test_two_pass_self_consistency_batch_preserved(conflicted_repo):
    """Orchestrator wiring pin: with two_pass + self-consistency + a raised
    ceiling, the opted-in draw is n_cap wide (the vote needs the full set) —
    the single-draw rule must not silently strip the vote from two-pass
    users."""
    import json

    from capybase.orchestrator import Orchestrator

    class RecordingTwoPassEngine:
        def __init__(self):
            self.recorded: list[int] = []

        def propose_two_pass(self, unit, context, *, n_samples, temperature):
            from capybase.adapters.llm_openai import LLMResponse
            self.recorded.append(n_samples)
            cand = CandidateResolution(
                candidate_id="c", unit_id=unit.unit_id, model_name="fake",
                resolved_text="    return 'hi' + 'howdy'", explanation="m",
                prompt_version="resolve_text_block.v6")
            return [cand] * n_samples

    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.two_pass = True
    cfg.model.enable_self_consistency = True
    cfg.model.samples_complex = 3
    cfg.tests.required = False
    # The deterministic layers must DECLINE so the two-pass branch is reached.
    cfg.future.enable_source_portfolio = False
    cfg.future.enable_docs_union = False
    cfg.future.enable_list_union = False
    engine = RecordingTwoPassEngine()
    orch = Orchestrator(
        cfg, repo=str(conflicted_repo["repo"]), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert not result.escalated, result.reason
    assert engine.recorded == [3], (
        f"two-pass + self-consistency must draw the full batch (n_cap=3), "
        f"got n_samples={engine.recorded}")


# ---------------------------------------------------------------------------
# S28-130 audit follow-up: synthetic mechanism units journal their
# deterministic provenance under their OWN unit id
# ---------------------------------------------------------------------------


def test_synthetic_unit_mechanism_mapping():
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=".", resolution_engine=None,
                        out=lambda *_a, **_k: None)

    def unit(uid):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="UU", unit_id=uid, unit_kind="whole_file",
            base=ConflictSide(label="BASE", text="b"),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
            original_worktree_text="x", marker_span=None,
        )

    assert orch._synthetic_unit_mechanism(
        unit("app.py:true_side_stage")) == "true_side_portfolio"
    assert orch._synthetic_unit_mechanism(
        unit("conflict_0084.py:wholesale_winner_floor")
    ) == "wholesale_winner_floor"
    assert orch._synthetic_unit_mechanism(
        unit("app.py:1:0:core")) == "deferred_core_split"
    # regular cascade units are NOT synthetic
    assert orch._synthetic_unit_mechanism(unit("app.py:1:0")) is None


def test_emit_synthetic_provenance_records_under_own_unit_id(repo):
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None,
                        out=lambda *_a, **_k: None)
    unit = _unit(False)
    unit.unit_id = "app.py:wholesale_winner_floor"
    unit.path = "app.py"
    orch._emit_synthetic_provenance(unit)
    events = [json.loads(l) for l in
              orch.paths.journal.read_text(encoding="utf-8").splitlines()
              if l.strip()]
    prov = [e for e in events
            if e["event_type"] == "synthetic_unit_provenance"]
    assert len(prov) == 1
    assert prov[0]["unit_id"] == "app.py:wholesale_winner_floor"
    assert prov[0]["payload"]["mechanism"] == "wholesale_winner_floor"
    # regular units emit nothing
    orch._emit_synthetic_provenance(_unit(False))
    events = [json.loads(l) for l in
              orch.paths.journal.read_text(encoding="utf-8").splitlines()
              if l.strip()]
    assert len([e for e in events
                if e["event_type"] == "synthetic_unit_provenance"]) == 1


def test_wholesale_floor_event_carries_unit_id():
    """The floor's gate evidence (winner + preservation) must be journaled
    under the synthetic unit's unit_id — pre-fix it carried only the path,
    so per-unit audits read the floor unit as LLM-without-evidence."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._wholesale_winner_floor)
    assert "unit_id=unit.unit_id" in src, (
        "the wholesale_winner_floor journal event must carry the synthetic "
        "unit's unit_id (S28-130)")


# ---------------------------------------------------------------------------
# S31-6 (S30-152): the repair-prompt size cap — the #size shattered route
# ---------------------------------------------------------------------------

def test_oversized_repair_routes_to_shattered_size():
    """The provider cliff (three sightings: repair-tier ~16K chars
    unparseable, comment pass 28.5K HTTP 400; every stored flight
    prompt ≤16K parses clean) — an oversized repair prompt never rides
    to the provider: the SHATTERED diff-window variant goes instead,
    tagged #size for offline attribution."""
    from capybase.resolution_engine import REPAIR_PROMPT_CHAR_CAP
    huge = _cand("x = 1\n" * 6000)  # ~36K chars once embedded
    prompt, pv, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=huge)
    assert pv == "shattered_repair.v1#size", pv
    assert len(prompt) <= REPAIR_PROMPT_CHAR_CAP, len(prompt)

    # the normal-size repair path is UNCHANGED (no size route)
    prompt2, pv2, _ = _engine().build_attempt_prompt(
        _unit(), _ctx(), failures=[_failure()], prev_candidate=_cand())
    assert pv2.startswith(PROMPT_REPAIR), pv2
    assert len(prompt2) <= REPAIR_PROMPT_CHAR_CAP


# ---------------------------------------------------------------------------
# RR-F-06 (REVIEW-REPORT): the shattered answer is a WINDOW snippet — it
# must splice back into the previous candidate, never ship as the entire
# resolved_text (the S31T8 polars-0014 fragment chain's first step).
# ---------------------------------------------------------------------------


def _prev_cand(text, version="cegis_repair.v2"):
    from capybase.conflict_model import CandidateResolution
    return CandidateResolution(
        candidate_id="u:1:a", unit_id="u:1", model_name="t",
        prompt_version=version, resolved_text=text, provenance="plain_llm")


def test_shattered_window_recovers_from_the_prompt():
    from capybase.resolution_engine import _shattered_window_from_prompt
    snippet = "\n".join(f"{i + 1:5d}| line {i}" for i in range(20, 37))
    prompt = f"```\n{snippet}\n```\n"
    assert _shattered_window_from_prompt(prompt) == (20, 37)  # [lo, hi)
    assert _shattered_window_from_prompt("no window here") is None


def test_shattered_answer_splices_back_not_replaces():
    """THE deletion fixed: a 60-line previous candidate keeps its lines
    outside the window; only the window changes."""
    from capybase.resolution_engine import _apply_shattered_window
    prev = "\n".join(f"prev {i}" for i in range(60))
    snippet_prompt = "```\n" + "\n".join(
        f"{i + 1:5d}| prev {i}" for i in range(20, 37)) + "\n```\n"
    answer = "\n".join(f"fixed {i}" for i in range(20, 37))
    cand = _prev_cand(answer).model_copy(update={
        "prompt_version": "shattered_repair.v1#size"})
    out = _apply_shattered_window(cand, _prev_cand(prev), snippet_prompt)
    lines = out.resolved_text.split("\n")
    assert len(lines) == 60  # full-size — the rest preserved
    assert lines[0] == "prev 0" and lines[59] == "prev 59"
    assert lines[20] == "fixed 20" and lines[36] == "fixed 36"
    assert out.provenance.endswith("+shattered_splice")


def test_shattered_prefix_echo_strips():
    """A model echoing the snippet's N| prefixes splices clean."""
    from capybase.resolution_engine import _apply_shattered_window
    prev = "\n".join(f"p {i}" for i in range(40))
    prompt = "```\n" + "\n".join(
        f"{i + 1:5d}| p {i}" for i in range(10, 28)) + "\n```\n"
    echoed = "\n".join(f"{i + 1:5d}| fixed {i}" for i in range(10, 28))
    cand = _prev_cand(echoed)
    out = _apply_shattered_window(cand, _prev_cand(prev), prompt)
    lines = out.resolved_text.split("\n")
    assert lines[10] == "fixed 10" and len(lines) == 40


def test_shattered_unrecoverable_window_rides_as_is():
    from capybase.resolution_engine import _apply_shattered_window
    cand = _prev_cand("snippet only")
    out = _apply_shattered_window(cand, _prev_cand("prev"), "no window")
    assert out.resolved_text == "snippet only"


def test_shattered_rr_n01_failed_candidate_never_splices():
    """RR-N-01: a failed/empty candidate's ``"".split("\\n")`` is
    ``[""]`` — splicing it EXCISED the whole error window from the
    previous candidate (one blank line where ~17 lines stood, and the
    full-file-minus-window text sailed past the caller's non-emptiness
    check). The splice returns the failed candidate UNCHANGED."""
    from capybase.resolution_engine import _apply_shattered_window
    prev = "\n".join(f"prev {i}" for i in range(60))
    snippet_prompt = "```\n" + "\n".join(
        f"{i + 1:5d}| prev {i}" for i in range(20, 37)) + "\n```\n"
    for kind in ("empty", "request_failed", "truncated", "parse_failed"):
        cand = _prev_cand("").model_copy(update={
            "prompt_version": "shattered_repair.v1#size",
            "failure_kind": kind})
        out = _apply_shattered_window(cand, _prev_cand(prev),
                                      snippet_prompt)
        assert out.resolved_text == ""            # unchanged — no excision
        assert not out.provenance.endswith("+shattered_splice")
    # whitespace-only output is the same class
    cand = _prev_cand("   \n  \n").model_copy(update={
        "prompt_version": "shattered_repair.v1#size"})
    out = _apply_shattered_window(cand, _prev_cand(prev), snippet_prompt)
    assert out.resolved_text == "   \n  \n"      # unspliced


def test_shattered_rr_n01_refusal_with_text_never_splices():
    """RR-N-01's addition over the report: a model_refusal can carry
    NON-empty text (the JSON needs_human flag) — the guard keys on
    failure_kind/needs_human, not emptiness alone, so refusal prose
    never enters the window."""
    from capybase.resolution_engine import _apply_shattered_window
    prev = "\n".join(f"prev {i}" for i in range(60))
    snippet_prompt = "```\n" + "\n".join(
        f"{i + 1:5d}| prev {i}" for i in range(20, 37)) + "\n```\n"
    refusal_text = "I cannot repair this window safely."
    cand = _prev_cand(refusal_text).model_copy(update={
        "prompt_version": "shattered_repair.v1#size",
        "failure_kind": "model_refusal", "needs_human": True})
    out = _apply_shattered_window(cand, _prev_cand(prev), snippet_prompt)
    assert out.resolved_text == refusal_text     # unspliced, own text
    assert not out.provenance.endswith("+shattered_splice")
    # needs_human alone (no failure_kind) is the same refusal class
    cand2 = _prev_cand(refusal_text).model_copy(update={
        "prompt_version": "shattered_repair.v1#size",
        "needs_human": True})
    out2 = _apply_shattered_window(cand2, _prev_cand(prev), snippet_prompt)
    assert out2.resolved_text == refusal_text


def test_the_shattered_caller_skips_failed_and_refused():
    """RR-N-01's caller-side wiring: the rescue loop's skip carries
    failure_kind/needs_human beside the emptiness check (the
    inspect.getsource convention — the splice's guards and the
    caller's must stay in lockstep)."""
    import inspect
    from capybase import orchestrator as orch_mod
    src = inspect.getsource(orch_mod.Orchestrator)
    needle = 'for _sh_cand in _shattered:'
    i = src.index(needle)
    window = src[i:i + 1600]
    assert '"failure_kind"' in window and "needs_human" in window, (
        "the shattered consumer's skip must check failure_kind and "
        "needs_human, not emptiness alone")


def test_the_shattered_branch_is_wired_in_propose():
    import inspect
    from capybase.resolution_engine import ResolutionEngine
    src = inspect.getsource(ResolutionEngine._propose_impl)
    assert 'prompt_version.startswith("shattered_repair")' in src
    assert "_apply_shattered_window" in src


def test_shattered_window_ignores_caret_diagnostics_in_the_error():
    """RR-F-06-REVIEW: rustc/gcc caret diagnostics ('123 | code') inside
    a multi-line error message must not shift the recovered window —
    the parse is scoped to the fenced snippet block."""
    from capybase.resolution_engine import _shattered_window_from_prompt
    err = ("error: bad thing\n"
           "  42 | let x = broken(\n"
           "     |          ^ missing argument")
    snippet = "\n".join(f"{i + 1:5d}| line {i}" for i in range(20, 37))
    prompt = f"error: {err}\n\n```\n{snippet}\n```\n"
    assert _shattered_window_from_prompt(prompt) == (20, 37)


def test_rr7_36_window_splice_context_law():
    """RR7-36 (fails pre-fix): the shattered answer's trailing-""
    split element spliced verbatim — a markdown-fenced answer (ends
    with a newline) injected a spurious BLANK between the window and
    the following lines. The RR3-14/RR4-16 context law through the
    shared helper: pop the element only when previous lines follow the
    window; a window running to the previous candidate's end KEEPS it
    (the answer's newline IS the file terminator)."""
    from types import SimpleNamespace as NS
    from capybase.resolution_engine import _apply_shattered_window
    from capybase.conflict_model import CandidateResolution
    NL = chr(10)
    prompt = ("The failing region follows." + NL + "```" + NL
              + "    2|def a():" + NL + "    3|    return 1" + NL
              + "```" + NL + "Correct ONLY these lines." + NL)
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m", prompt_version="v",
        resolved_text="def fixed():" + NL + "    return 9" + NL,
        provenance="plain_llm")
    out = _apply_shattered_window(
        cand, NS(resolved_text="x = 1" + NL + "def a():" + NL
                 + "    return 1" + NL + "y = 2" + NL),
        prompt)
    assert out.resolved_text == ("x = 1" + NL + "def fixed():" + NL
                                 + "    return 9" + NL + "y = 2" + NL)
    # CONTROL: window to EOF — the answer's terminator survives
    out2 = _apply_shattered_window(
        cand, NS(resolved_text="x = 1" + NL + "def a():" + NL
                 + "    return 1" + NL), prompt)
    assert out2.resolved_text == ("x = 1" + NL + "def fixed():" + NL
                                  + "    return 9" + NL)


def test_rr13_18_hi_expansion_runs_after_lo_expansion():
    """RR13-18 (fails pre-fix): every successful exit from the lo walk
    returned hi UNCHANGED — the hi expansion only ran when the lo walk
    exhausted its 10 lines, so a window whose lower edge settled (any
    safe-started or blank line nearby) never expanded its UPPER edge:
    the window cut mid-comment / mid-macro while both edges were
    supposed to reach safe boundaries. lo is computed first, then hi
    expands (the blueprint's restructure; the early-return ladder
    became break-and-continue)."""
    from capybase.resolution_engine import _expand_to_safe_boundary as E
    # hi lands MID-COMMENT: pre-fix returned (1, 2); post-fix hi
    # reaches the blank line at 4
    lines = ("int a;\nint target;\n// tail comment line one\n"
             "// tail comment line two\n\n").splitlines()
    assert E(lines, 1, 2) == (1, 4)
    # lo expansion still works (blank above an unsafe-start window
    # line), and hi expands in the SAME call
    lines2 = ("\n    continuation_of_stmt;\n// tail one\n\n").splitlines()
    out = E(lines2, 1, 2)
    assert out == (0, 3)     # lo up to the blank, hi down to the blank
