"""RP12 (the M8 arc, the corrected label / M8-K): the planner
fabric adapter + PlannerPolicy — the Claim+Evidence+Policy+Decision
records ride the planner's rescue decisions, and the OFFLINE
replayer re-runs policy against recorded evidence ("would planner
vN have transported O17" — no model call, no recompile), with the
PROVIDER axis on every record.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.evidence_fabric import EntityRef, Fabric
from capybase.evidence_replay import replay_decisions
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.plan_fabric_adapter import (
    PREDICATE_FOR_PLAN_STATE,
    adapt_replay_plan,
    plan_claim_keys,
    plan_shadow_parity,
    provider_axis,
)
from capybase.policies import (
    PlannerPolicy,
    PlannerStrictPolicy,
)
from capybase.replay_plan import (
    ReplayObligationState,
    build_replay_plan,
)
from capybase.resolution_engine import ResolutionEngine
from capybase.upstream_check import (
    UpstreamEvidenceLevel,
    UpstreamVerdict,
)

from tests.conftest import git


def _cand():
    return EntityRef("candidate", "s:step1")

def _ob(oid, post=("    return 10",), span=(2, 2), path="f.py"):
    return PatchObligation(
        obligation_id=oid, path=path, operation="MODIFY",
        source_span=span, target_span=span,
        preimage=("    return 1",), postimage=tuple(post),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=tuple(post))


def _rescue_plan():
    """One DIRECT_TRANSPORT obligation — the fully-verified
    shape."""
    obligations = [_ob("O17")]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        transport_ops={"O17": {"file": "f.py", "span": (2, 2),
                               "content": ("    return 10",)}})
    assert plan is not None
    return plan, obligations


def _defer_plan():
    """One RESIDUAL obligation — the honest defer shape."""
    obligations = [_ob("O18", post=("    return 20",))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1")
    assert plan is not None
    return plan, obligations


def test_adapter_two_independence_groups_and_the_provider_axis():
    plan, _ = _rescue_plan()
    fab = adapt_replay_plan(
        plan, stopped_oid="c0", candidate_ref=_cand(),
        provider="provider-alpha")
    keys = plan_claim_keys(plan, _cand())
    assert len(keys) == 1
    assert keys[0][0] == "DIRECTLY_TRANSPORTED_BY"
    assert fab.claim_state(keys[0]) == "ESTABLISHED"
    groups = {r.independence_group for r in fab.evidence_for(keys[0])}
    # MOVED-LAW PIN (RR34-32): the groups carry the pass identity
    # (stopped oid + candidate stable_id) — the same stopped commit
    # rescued at two steps must never merge into one witness group.
    _sid = _cand().stable_id
    assert groups == {f"plan:c0:{_sid}", f"verify:c0:{_sid}"}
    classes = {r.evidence_class for r in fab.evidence_for(keys[0])}
    assert classes == {"DIRECT_OBSERVATION", "PROOF"}
    # the PROVIDER axis rides every record
    providers = {r.raw_details.get("provider")
                 for r in fab.evidence_for(keys[0])}
    assert providers == {"provider-alpha"}
    assert provider_axis(fab.evidence_for(keys[0])) == \
        {"provider-alpha": 2}


def test_upstream_proofs_attach_to_satisfied_claims():
    obligations = [_ob("O17", post=("C2",))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        satisfied_oids=["O17"])
    assert plan is not None
    verdict = UpstreamVerdict(
        "O17", True,
        level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
        where=("f.py", 2, 2),
        evidence=("target f.py holds the postimage verbatim "
                  "(lines 2-2)",))
    fab = adapt_replay_plan(
        plan, stopped_oid="c0", candidate_ref=_cand(),
        upstream_verdicts=(verdict,))
    key = plan_claim_keys(plan, _cand())[0]
    assert key[0] == "SATISFIED_UPSTREAM_BY"
    assert fab.claim_state(key) == "ESTABLISHED"
    producers = {r.producer for r in fab.evidence_for(key)}
    assert "upstream-check/check_commit_upstream" in producers
    groups = {r.independence_group for r in fab.evidence_for(key)}
    _sid = _cand().stable_id
    assert groups == {f"plan:c0:{_sid}", f"verify:c0:{_sid}",
                      f"upstream:c0:{_sid}"}


def test_planner_policy_verdicts():
    plan, _ = _rescue_plan()
    fab = adapt_replay_plan(plan, stopped_oid="c0",
                            candidate_ref=_cand())
    decision = PlannerPolicy().decide_keys(
        fab, plan_claim_keys(plan, _cand()))
    assert decision.result == "RESCUE_ALLOWED"
    assert decision.rule_path == "v1:fully-verified"

    dplan, _ = _defer_plan()
    dfab = adapt_replay_plan(dplan, stopped_oid="c0",
                             candidate_ref=_cand())
    ddecision = PlannerPolicy().decide_keys(
        dfab, plan_claim_keys(dplan, _cand()))
    assert ddecision.result == "DEFERRED_TO_RESOLVER"
    assert ddecision.rule_path == "v1:has-residual-or-unsupported"

    # unknown never authorizes: a declared-but-unobserved claim
    empty = Fabric()
    key = plan_claim_keys(plan, _cand())[0]
    empty.declare(key[0],
                  EntityRef("plan_obligation", "O17"),
                  _cand())
    udecision = PlannerPolicy().decide_keys(empty, [key])
    assert udecision.result == "DEFERRED_TO_RESOLVER"
    assert udecision.rule_path == "v1:unknown-or-mixed"


def test_the_rejected_plan_records_ride_the_decline():
    # the review's probe, pinned: a plan the whole-plan verifier
    # REJECTED is observed WITHOUT the proof — the writer's word
    # alone leaves the claims UNKNOWN, the policy defers
    # (unknown-or-mixed), and parity AGREES with the fall-through;
    # the orchestrator wires this shape at the
    # plan_verification_failed decline
    plan, _ = _rescue_plan()
    fab = adapt_replay_plan(
        plan, stopped_oid="c0", candidate_ref=_cand(),
        verify_reasons=("O17: unaccounted",))
    keys = plan_claim_keys(plan, _cand())
    assert fab.claim_state(keys[0]) == "UNKNOWN"
    decision = PlannerPolicy().decide_keys(fab, keys)
    assert decision.result == "DEFERRED_TO_RESOLVER"
    assert decision.rule_path == "v1:unknown-or-mixed"
    assert plan_shadow_parity(
        plan, fab, candidate_ref=_cand(),
        legacy_rescued=False) == (True, [])


def test_shadow_parity_both_ways():
    plan, _ = _rescue_plan()
    fab = adapt_replay_plan(plan, stopped_oid="c0",
                            candidate_ref=_cand())
    assert plan_shadow_parity(plan, fab,
                              candidate_ref=_cand(),
                              legacy_rescued=True) == (True, [])
    agree, disc = plan_shadow_parity(
        plan, fab, candidate_ref=_cand(),
        legacy_rescued=False)
    assert not agree and disc


def test_the_strict_counterfactual_without_upstream_proof():
    # THE offline question at pure level: same plan, same writer's
    # account, NO upstream verdicts — v1 ALLOWS the rescue, the
    # STRICT shadow DEFERS (the writer's classification alone no
    # longer upgrades to satisfied)
    obligations = [_ob("O17", post=("C2",))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        satisfied_oids=["O17"])
    assert plan is not None
    fab = adapt_replay_plan(plan, stopped_oid="c0",
                            candidate_ref=_cand())
    keys = plan_claim_keys(plan, _cand())
    assert PlannerPolicy().decide_keys(fab, keys).result == \
        "RESCUE_ALLOWED"
    strict = PlannerStrictPolicy().decide_keys(fab, keys)
    assert strict.result == "DEFERRED_TO_RESOLVER"
    assert strict.rule_path == "v2:upstream-proof-required"
    # with the proof record the strict policy agrees again
    verdict = UpstreamVerdict(
        "O17", True,
        level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
        where=("f.py", 2, 2), evidence=("verbatim",))
    fab2 = adapt_replay_plan(
        plan, stopped_oid="c0", candidate_ref=_cand(),
        upstream_verdicts=(verdict,))
    assert PlannerStrictPolicy().decide_keys(
        fab2, keys).result == "RESCUE_ALLOWED"


class CountingClient:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "the model was called",
             "explanation": "x", "self_reported_confidence": 0.8}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake-profile"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _adjacent_conflict_repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_records_ride_the_live_decision_and_replay_offline(
        tmp_path, monkeypatch):
    # end-to-end: the rescue run journals the fabric events + the
    # PlannerPolicy decision; the OFFLINE replay re-derives the
    # decision from the journal alone (no model call, no
    # recompile); the strict override answers the counterfactual
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _adjacent_conflict_repo(tmp_path, "fabric")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    assert client.calls == 0
    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    events = [json.loads(ln) for ln in
              journal.read_text().splitlines()]
    decisions = [e for e in events
                 if e.get("event_type") == "decision_made"]
    assert any(d["payload"]["policy_name"] == "PlannerPolicy"
               and d["payload"]["result"] == "RESCUE_ALLOWED"
               for d in decisions)
    shadow = [e for e in events
              if e.get("event_type")
              == "replay_plan_fabric_shadow"]
    assert shadow and shadow[0]["payload"]["agrees"]

    # THE OFFLINE REPLAY: same journal, same decision — the
    # determinism audit (no model call, no recompile, no rerun).
    # The STRICT override ALSO agrees here: the live records carry
    # RP6's upstream proofs, so the strict bar is met offline —
    # the counterfactual DIVERGENCE (satisfied without proof =>
    # the stricter planner defers) is the pure-level pin above
    base = replay_decisions(journal)
    assert base["decisions"] >= 1
    planner_base = [d for d in base["diverged"]
                    if d.get("policy") == "PlannerPolicy"]
    assert not planner_base, base
    strict = replay_decisions(
        journal,
        policies={"PlannerPolicy": PlannerStrictPolicy})
    planner_diverged = [d for d in strict["diverged"]
                        if d.get("policy") == "PlannerPolicy"]
    assert not planner_diverged, strict


def test_rr18_15_upstream_proof_gates_polarity_class_freshness():
    """RR18-15 (fails pre-fix): the strict policy's proof test
    matched the producer prefix ALONE — an upstream-check record
    with CONTRADICT polarity (the checker found the effect MISSING)
    counted as proof of satisfaction, and an ADVISORY-class record
    upgraded the obligation. Both semantic axes gate now: SUPPORT
    polarity and an establishing class (the freshness axis rides
    freshness()'s own law when current is supplied)."""
    from capybase.evidence_fabric import (
        CLASS_ADVISORY, CLASS_PROOF, POLARITY_CONTRADICT,
        POLARITY_SUPPORT, EvidenceRecord,
    )
    obligations = [_ob("O17", post=("C2",))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        satisfied_oids=["O17"])
    assert plan is not None
    keys = plan_claim_keys(plan, _cand())
    sat = [k for k in keys if "SATISFIED" in k[0]]
    assert sat

    def _fab_with(polarity, cls):
        fab = adapt_replay_plan(plan, stopped_oid="c0",
                                candidate_ref=_cand())
        for k in sat:
            fab.observe(
                EvidenceRecord(
                    id=f"r-{polarity}-{cls}",
                    producer="upstream-check/ast",
                    assertion="upstream check", polarity=polarity,
                    evidence_class=cls, independence_group="",
                    subjects=(_cand(),)),
                claims=[k])
        return fab

    # a CONTRADICT record from the same producer is NOT proof
    assert PlannerStrictPolicy().decide_keys(
        _fab_with(POLARITY_CONTRADICT, CLASS_PROOF),
        keys).result == "DEFERRED_TO_RESOLVER"
    # an ADVISORY-class SUPPORT record is not proof either
    assert PlannerStrictPolicy().decide_keys(
        _fab_with(POLARITY_SUPPORT, CLASS_ADVISORY),
        keys).result == "DEFERRED_TO_RESOLVER"
    # the honest shape passes: SUPPORT + PROOF
    assert PlannerStrictPolicy().decide_keys(
        _fab_with(POLARITY_SUPPORT, CLASS_PROOF),
        keys).result == "RESCUE_ALLOWED"


def test_rr19_45_policy_execution_errors_are_reported_never_fatal(tmp_path):
    """RR19-45 (fails pre-fix on both legs): the docstring's contract —
    'unresolved: [{policy, reason}] — ... (reported, never fatal)' — was
    violated twice: a policy EXECUTION error (a legacy journal's obsolete
    claim schema raising inside decide_keys) killed the whole replay at
    the failing decision, losing visibility into every remaining one;
    and a pre-configured policy INSTANCE in the public policies= channel
    crashed on cls(). Errors are now recorded by name and the replay
    walks on; instances pass through the registry untouched."""
    import json as _json
    from types import SimpleNamespace as NS
    from capybase.evidence_replay import (
        EVENT_DECISION_MADE, replay_decisions)

    class _Boom:
        name = "boom_policy"
        def decide_keys(self, fab, keys, current=None):
            raise KeyError("obsolete_claim_schema")

    # a journal with two decisions; the boom policy raises on both —
    # pre-fix the FIRST raise killed the replay (decisions never
    # counted past it); post-fix both are unresolved and the walk ends
    events = []
    for k in range(2):
        events.append((EVENT_DECISION_MADE, {
            "policy_name": "boom_policy", "policy_version": "1",
            "result": "allow", "rule_path": "r1",
            "input_claims": [["a", "b"]], "evidence_ids": []}))
    jp = tmp_path / "journal.jsonl"
    jp.write_text("\n".join(
        _json.dumps({"event_type": et, "payload": p}) for et, p in events)
        + "\n", encoding="utf-8")
    report = replay_decisions(jp, policies={"boom_policy": _Boom()})
    assert report["decisions"] == 2
    assert len(report["unresolved"]) == 2, report["unresolved"]
    assert all("policy execution error: KeyError" in u["reason"]
               for u in report["unresolved"]), report["unresolved"]
    # the walk continues past an execution error: a healthy policy
    # after the failing one still agrees
    class _Ok:
        def decide_keys(self, fab, keys, current=None):
            return NS(result="allow", rule_path="r1")
    events.append((EVENT_DECISION_MADE, {
        "policy_name": "ok_policy", "policy_version": "1",
        "result": "allow", "rule_path": "r1",
        "input_claims": [["a", "b"]], "evidence_ids": []}))
    jp.write_text("\n".join(
        _json.dumps({"event_type": et, "payload": p}) for et, p in events)
        + "\n", encoding="utf-8")
    report2 = replay_decisions(
        jp, policies={"boom_policy": _Boom(), "ok_policy": _Ok})
    assert report2["decisions"] == 3
    assert report2["agreed"] == 1 and len(report2["unresolved"]) == 2


def test_rr19_53_mismatched_upstream_verdict_observes_not_crashes():
    """RR19-53 (fails pre-fix): the upstream loop built its claim key
    with ALREADY_SATISFIED unconditionally while the declare loop only
    declared the plan's OWN states — an advisory satisfied verdict for
    an obligation the planner classified otherwise (transformed,
    direct-transported; the check runs independently of the planner)
    hit Fabric.observe's declare-before-observe contract as an uncaught
    KeyError. Every observed claim is now pre-declared (idempotent —
    the matching case is a no-op). CALIBRATION: the orchestrator's
    fabric call is already shadow-guarded ('the records are a shadow,
    never a gate' — a replay_plan_error event, not an abort), so the
    crash never killed a rebase; the fix honors the fabric contract at
    the adapter itself."""
    plan, _ = _rescue_plan()  # O17 classified DIRECT_TRANSPORT
    verdict = UpstreamVerdict(
        "O17", True,
        level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
        where=("f.py", 2, 2),
        evidence=("target f.py holds the postimage verbatim",))
    fab = adapt_replay_plan(
        plan, stopped_oid="c0", candidate_ref=_cand(),
        upstream_verdicts=(verdict,))
    from capybase.plan_fabric_adapter import plan_claim_key
    key = plan_claim_key("O17", ReplayObligationState.ALREADY_SATISFIED,
                         _cand())
    assert fab.claim_state(key) == "ESTABLISHED"
    assert any(r.producer == "upstream-check/check_commit_upstream"
               for r in fab.evidence_for(key))


def test_rr21_33_plan_claim_key_names_the_bad_ref_loudly():
    """RR21-33 (fails pre-fix at the AttributeError): plan_claim_key
    inline-dereferenced EntityRef.coerce(candidate_ref).text — an
    unparseable ref crashed offline decision replay with a bare
    AttributeError. RR19-75's law (unit_claim_key) applies: the
    tolerant 'candidate:?' fallback stays DECLINED (a fabricated key
    matches nothing on the fabric and the parity gate reports phantom
    discrepancies) — loud and named, matching adapt_plan's own
    intake validation."""
    import pytest
    from capybase.plan_fabric_adapter import plan_claim_key
    from capybase.replay_plan import ReplayObligationState
    for bad in (None, "", "not a ref!!"):
        with pytest.raises(ValueError, match="parseable ref"):
            plan_claim_key("ob_1",
                            ReplayObligationState.DIRECT_TRANSPORT, bad)
    key = plan_claim_key("ob_1",
                         ReplayObligationState.DIRECT_TRANSPORT,
                         "candidate:abc")
    assert key == ("plan:direct_transport", "plan_obligation:ob_1",
                   "candidate:abc") or key[2] == "candidate:abc"
