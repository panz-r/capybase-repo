"""A coherence failure the region causes is the unit's (brace_depth.py).

php-history-0037: both arms of a block left it at net brace depth +2 (they
open braces that the lines AFTER the block close); the model's region was
self-contained at 0, those lines over-closed, and the whole-file coherence
check failed on a line outside the unit. The failure read as context-owned
(the latch that skips the model re-resolve), so nothing re-asked the unit.
The region's depth disagreement with its arms now names the unit, hands it
the depths as the failure, and leaves the context-owned latch alone.
"""
from __future__ import annotations

from pathlib import Path

from capybase.brace_depth import (
    depth_disagreements,
    depth_feedback,
    net_brace_depth,
)
from capybase.config import Config
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.verification import VerificationFailure

PATH = "ext/f.c"
CUR = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 1;\n"        # net +2
REP = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 2;\n"        # net +2
WEAVE = "\tif (a && b) {\n\t\t\tx = 3;\n\t}\n"          # net 0: self-contained
ORIGINAL = ("int f(void) {\n<<<<<<< A\n" + CUR + "=======\n" + REP
            + ">>>>>>> B\n\t\t}\n\t}\n\treturn 0;\n}\n")


def _unit(span=(1, 9), cur=CUR, rep=REP, uid="ext/f.c:1:0") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=ORIGINAL, marker_span=span,
        structural_metadata={})


def _cand(unit, text, provenance="plain_llm") -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:weave", unit_id=unit.unit_id,
        model_name="m", prompt_version="v", resolved_text=text,
        provenance=provenance)


def test_net_depth_ignores_strings_and_comments():
    assert net_brace_depth(CUR, "c") == 2
    assert net_brace_depth("{ } { }", "c") == 0
    assert net_brace_depth('char s[] = "{"; /* } */ // {\n', "c") == 0
    assert net_brace_depth("", "c") == 0


def test_only_an_agreeing_pair_of_arms_can_disagree_with_the_region():
    u = _unit()
    weave, take = _cand(u, WEAVE), _cand(u, CUR)
    assert depth_disagreements([(u, weave)], "c") == [(0, 2, 0)]
    assert depth_disagreements([(u, take)], "c") == []        # a side: agrees
    # the arms disagree with each other: the surroundings' expectation is
    # not known, so nothing is claimed
    v = _unit(rep="\tif (a && b) {\n\t\tx = 2;\n\t}\n")
    assert depth_disagreements([(v, _cand(v, WEAVE))], "c") == []
    # a blank arm: no agreement to appeal to
    w = _unit(rep="")
    assert depth_disagreements([(w, _cand(w, WEAVE))], "c") == []
    # a whole-file unit has no arms
    whole = _unit(span=None)
    assert depth_disagreements([(whole, _cand(whole, WEAVE))], "c") == []
    # every disagreeing unit, in file order
    a, b = _unit((1, 9), uid="ext/f.c:1:0"), _unit((20, 28), uid="ext/f.c:1:1")
    both = depth_disagreements(
        [(a, _cand(a, WEAVE)), (b, _cand(b, WEAVE))], "c")
    assert [i for i, _d, _g in both] == [0, 1]


def test_the_feedback_states_both_depths():
    text = depth_feedback(2, 0)
    assert "net brace depth is +0" in text and "block at +2" in text
    assert "keep the region's net depth at +2" in text
    assert depth_feedback(-1, 3).count("+3") == 1 and "block at -1" in depth_feedback(-1, 3)


def _orch(tmp_path: Path) -> Orchestrator:
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return Orchestrator(Config(), repo=str(repo), resolution_engine=None)


def _events(orch, name):
    return [e.payload for e in orch.journal.read_events() if e.event_type == name]


def test_the_imbalance_is_the_regions_own_not_the_contexts(tmp_path):
    u = _unit()
    # composed: int f(void) { / the weave (3 lines, depth 0) / } } ... — the
    # first over-closing brace sits AFTER the unit's composed range
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message=("splice coherence: unbalanced braces at line 5 (extra "
                 "closing brace — depth went negative (remove a stray '}' "
                 "near line 5))"),
        detail={"brace_imbalance_line": 5})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=True)
    attributions = [e for e in _events(orch, "candidate_validated")
                    if e.get("fault_attribution")]
    att, = attributions
    assert att["fault_attribution"] == "brace_depth_disagreement"
    assert att["attributed_unit_index"] == 0
    assert att["arms_net_depth"] == 2 and att["region_net_depth"] == 0
    assert att["units_at_fault"] == [0]
    # the context-owned latch — the one that skips the unit's re-resolve —
    # never engaged for this path
    assert _events(orch, "context_failure_detected") == []
    assert PATH not in getattr(orch, "_context_owned_failure", set())


def test_a_line_inside_the_unit_keeps_its_own_attribution(tmp_path):
    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message="splice coherence: unbalanced braces at line 2 (brace mismatch)",
        detail={"brace_imbalance_line": 2})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=True)
    # already the disagreeing unit's: nothing to re-attribute
    assert not [e for e in _events(orch, "candidate_validated")
                if e.get("fault_attribution") == "brace_depth_disagreement"]
    assert _events(orch, "context_failure_detected") == []


def test_a_region_that_agrees_with_its_arms_stays_context_owned(tmp_path):
    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message="splice coherence: unbalanced braces at line 9 (brace mismatch)",
        detail={"brace_imbalance_line": 9})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, CUR))], ORIGINAL, [failure],     # a side: depth +2
        deterministic_only=True)
    assert not [e for e in _events(orch, "candidate_validated")
                if e.get("fault_attribution") == "brace_depth_disagreement"]
    ev, = _events(orch, "context_failure_detected")
    assert ev["path"] == PATH


def test_depth_owned_imbalance_skips_pre_model_side_pick_so_model_sees_feedback(tmp_path):
    """php-history-0037: when brace_depth_disagreement owns the failure during
    a model-allowed repair round, pre-model side-pick must NOT preempt
    _resolve_unit — the model must receive depth_feedback first."""
    from types import SimpleNamespace
    from capybase.conflict_model import VerificationResult
    from capybase.unit_outcomes import UnitOutcome

    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message=("splice coherence: unbalanced braces at line 5 (extra "
                 "closing brace — depth went negative (remove a stray '}' "
                 "near line 5))"),
        detail={"brace_imbalance_line": 5})
    orch = _orch(tmp_path)
    # Even if verify_file would accept current's side, side-pick must not steal
    # the turn from the model re-resolve when _depth_owned is True.
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **kw: VerificationResult(
            candidate_id="sp", unit_id=u.unit_id, passed=True, hard_failures=[]))
    seen_failures: list[str] = []
    repaired_cand = _cand(u, "\tif (a && b) {\n\t\tif (c) {\n\t\t\tx = 3;\n")

    def fake_resolve(unit, seed_failures=None, **kw):
        seen_failures.extend(
            getattr(f, "message", "") or str(f) for f in (seed_failures or ()))
        return UnitOutcome(unit=unit, accepted=repaired_cand)

    orch._resolve_unit = fake_resolve
    got = orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=False)
    assert _events(orch, "side_pick_applied") == []
    assert any("net brace depth is +0" in m and "keep the region's net depth at +2" in m
               for m in seen_failures)
    assert got is not None and got[0][1].resolved_text == repaired_cand.resolved_text


# ---------------------------------------------------------------------------
# the same fact at the answer's own validation (BraceDepthValidator)
# ---------------------------------------------------------------------------

def _run_config(repo) -> Config:
    """The hermetic harness's terms: one sample, no critic script, no
    per-unit compile (the partial snippets the harness feeds are not
    whole files), the LLM reached for the conflict."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    cfg.tests.required = False
    cfg.validation.enable_per_unit_syntax_check = False
    cfg.future.enable_source_portfolio = False
    return cfg


def test_the_unit_gate_refuses_a_region_that_disagrees_with_its_arms(conflicted_repo):
    """php-history-0095, fmt-history-0005: both arms left the block at one
    net depth and the answer left it at another — the first had swallowed
    the closing brace of the construct around the block — and the unit
    validation passed it. The fact was computed only by the whole-file
    fault attribution, after the gate failed. It is judged where the
    answer stands now, with the depths as the failure."""
    orch = Orchestrator(_run_config(conflicted_repo["repo"]),
                        repo=str(conflicted_repo["repo"]))
    unit, = orch.inspect().units_by_path["app.py"]
    # the counter is trusted through the file's own pristine sides
    assert sorted(orch.verification.pristine_sides_of("app.py")) == sorted(
        [conflicted_repo["current"], conflicted_repo["replayed"]])

    slip = _cand(unit, "    return 'hi' + 'howdy'\n}")       # net -1, arms 0
    refused = orch.verification.verify(unit, slip)
    assert not refused.passed
    failure, = refused.hard_failures
    assert failure.validator == "brace_depth"
    assert "net brace depth is -1" in failure.message
    assert "keep the region's net depth at +0" in failure.message
    assert failure.detail == {"brace_depth_region": -1, "brace_depth_arms": 0}
    assert refused.features["brace_depth"] == "disagrees"

    kept = orch.verification.verify(unit, _cand(unit, "    return 'hi' + 'howdy'"))
    assert kept.passed, [f.message for f in kept.hard_failures]
    assert kept.features["brace_depth"] == "agrees"


def test_the_depth_is_not_judged_where_the_counter_cannot_be_trusted(conflicted_repo):
    """The whole-file brace gate's own exemption: a pristine side that
    fails the counter (preprocessor-blind) leaves the count unreliable,
    and a session with no sides to read claims nothing either."""
    orch = Orchestrator(_run_config(conflicted_repo["repo"]),
                        repo=str(conflicted_repo["repo"]))
    unit, = orch.inspect().units_by_path["app.py"]
    slip = _cand(unit, "    return 'hi' + 'howdy'\n}")

    orch.verification.pristine_sides_of = lambda path: ["def broken(:\n}\n"]
    untrusted = orch.verification.verify(unit, slip)
    assert untrusted.passed, [f.message for f in untrusted.hard_failures]
    assert untrusted.features["brace_depth"] == "unjudged"

    orch.verification.pristine_sides_of = None
    assert orch.verification.verify(unit, slip).features["brace_depth"] == "unjudged"


def test_arms_that_disagree_or_a_whole_file_unit_claim_nothing(conflicted_repo):
    orch = Orchestrator(_run_config(conflicted_repo["repo"]),
                        repo=str(conflicted_repo["repo"]))
    unit, = orch.inspect().units_by_path["app.py"]
    engine = orch.verification
    weave = "\tif (a) {\n\t\tx = 3;\n\t}\n"
    # the arms disagree with each other: the surroundings' expectation is
    # not known
    split = unit.model_copy(update={
        "current": ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="if a:\n"),
        "replayed": ConflictSide(label="REPLAYED_COMMIT_SIDE", text="if b: {\n")})
    out = engine.verify(split, _cand(split, weave))
    assert out.passed and "brace_depth" not in out.features
    # a blank arm: no agreement to appeal to
    blank = unit.model_copy(update={
        "replayed": ConflictSide(label="REPLAYED_COMMIT_SIDE", text="")})
    assert "brace_depth" not in engine.verify(blank, _cand(blank, weave)).features
    # a whole-file unit has no arms to appeal to
    whole = unit.model_copy(update={"marker_span": None})
    out = engine.verify(whole, _cand(whole, weave))
    assert "brace_depth" not in out.features


class _CapturingClient:
    """Canned answers in order; keeps the prompt of every call."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.prompts.append(messages[-1]["content"])
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=self.responses.pop(0))


def test_the_slip_is_refused_before_the_file_gate_and_the_retry_sees_the_depths(
        conflicted_repo):
    """The retry that follows is the unit's own — the whole-file repair
    budget is not spent on a slip the answer's gate can see."""
    import json
    from capybase.resolution_engine import ResolutionEngine

    repo = conflicted_repo["repo"]
    client = _CapturingClient([
        json.dumps({"resolved_text": "    return 'hi' + 'howdy'\n}",
                    "explanation": "merge", "self_reported_confidence": 0.8}),
        json.dumps({"resolved_text": "    return 'hi' + 'howdy'",
                    "explanation": "merge", "self_reported_confidence": 0.8}),
    ])
    cfg = _run_config(repo)
    orch = Orchestrator(cfg, repo=str(repo),
                        resolution_engine=ResolutionEngine(cfg.model, client=client),
                        out=lambda *_a, **_k: None)
    result = orch.run()
    refused = [f for e in orch.journal.read_events()
               if e.event_type == "candidate_validated" and not e.payload["passed"]
               for f in e.payload["hard_failures"]]
    assert any("net brace depth is -1" in m for m in refused), refused
    assert len(client.prompts) >= 2
    assert ("net brace depth is -1" in client.prompts[1]
            and "keep the region's net depth at +0" in client.prompts[1])
    assert not result.escalated, result.reason
    assert "    return 'hi' + 'howdy'" in (repo / "app.py").read_text()


def test_a_deterministic_composition_is_not_judged_the_file_gate_cures_it(conflicted_repo):
    """A side rule's or a combination's region is the file's to balance:
    the whole-file gate's coherence repair does it without a model call,
    and most of the trial rows that repair rescued ship such a
    composition. The refusal is the model's own answer's."""
    orch = Orchestrator(_run_config(conflicted_repo["repo"]),
                        repo=str(conflicted_repo["repo"]))
    unit, = orch.inspect().units_by_path["app.py"]
    for provenance in ("combination_search", "deterministic_structural",
                       "deterministic_empty_side", ""):
        out = orch.verification.verify(
            unit, _cand(unit, "    return 'hi' + 'howdy'\n}", provenance))
        assert out.passed, (provenance, [f.message for f in out.hard_failures])
        assert "brace_depth" not in out.features, provenance
    # a decorated model stamp is still the model's
    refused = orch.verification.verify(
        unit, _cand(unit, "    return 'hi' + 'howdy'\n}", "plain_llm+intent_coverage"))
    assert not refused.passed and refused.features["brace_depth"] == "disagrees"
