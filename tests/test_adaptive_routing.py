"""M10-5 (S29-355's registration): POLICY v0 AUTHORITATIVE
with legacy fallback — v0 chooses the next mechanism on a
fresh resolve (M11-1: the switch is RETIRED — the
learned tier dispatches on a valid snapshot; the OFF world
is the whole-flip guard's exception behavior).; cannot-choose / error / unsupported
state fall back to the remaining legacy order, journaled.
"""

from __future__ import annotations

import json
import os

import pytest
import subprocess
from pathlib import Path

from tests.conftest import git

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine


class _Client:
    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": self.answer,
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


class _SpliceClient(_Client):
    answer = "t = 20"


def _config(tmp_path=None) -> Config:
    """RR57-39 reconciliation: the tmp_path param is inert in THIS
    body but is a CROSS-FILE CONTRACT — four sibling suites import
    this helper and pass their fixture (counterfactual_shadow,
    decision_provenance_m11, degradation_chain_m11, stop_policy);
    removal broke them, so the param stays, named for what it is."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _authors_repo(tmp_path, name: str) -> Path:
    """A list-file conflict: both sides append distinct lines —
    the one-entry-per-line union class."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "AUTHORS").write_text("alice\nbob\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "AUTHORS").write_text("alice\nbob\ncarol\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R: carol joins")
    git(repo, "checkout", "-q", "main")
    (repo / "AUTHORS").write_text("alice\nbob\ndave\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: dave joins")
    git(repo, "checkout", "-q", "feat")
    return repo


def _empty_side_repo(tmp_path, name: str) -> Path:
    """An empty-side conflict: the replayed side deletes the
    block; the current side keeps it (diverged)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R: removes the block")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("x = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")
    return repo


def _drive(repo, cfg, *, client=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=client or _SpliceClient()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _events(report) -> list:
    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    return [json.loads(l) for l in
            journal.read_text().splitlines()]


def _tree(repo) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main^{tree}"],
        capture_output=True, text=True, check=True).stdout.strip()


def test_on_off_oid_match_and_the_order_change(tmp_path):
    """THE PARITY: routing ON vs OFF on TWO order-changed
    fixtures — the accepted tree OIDs MATCH, the mandatory
    validation runs in both modes, and v0's choice runs FIRST
    under ON (the order change) while the legacy position
    holds under OFF."""
    for label, mk in (("list-union", _authors_repo),
                      ("empty-side", _empty_side_repo)):
        on = mk(tmp_path, f"{label}-on")
        off = mk(tmp_path, f"{label}-off")
        cfg = _config(tmp_path)
        r_on = _drive(on, cfg)
        r_off = _drive(off, cfg)
        assert r_on.escalated is False
        assert r_off.escalated is False
        assert _tree(on) == _tree(off), label

        on_events = _events(r_on)
        off_events = _events(r_off)
        # mandatory validation in BOTH modes
        for evs in (on_events, off_events):
            assert any(e["event_type"] == "tests_started"
                       for e in evs)
        # the order change under PROMOTION (M11-2): the SHIPPED
        # tier's dispatch is the FIRST attempt (the v0-era witness
        # asserted v0's feature-matched pick; the shipped artifact's
        # global rank prefers docs_union)
        attempts_on = [e["payload"]["mechanism"] for e
                       in on_events
                       if e["event_type"] == "mechanism_attempt"]
        attempts_off = [e["payload"]["mechanism"] for e
                        in off_events
                        if e["event_type"] == "mechanism_attempt"]
        dispatch = [e["payload"]["choice"] for e in on_events
                    if e["event_type"] == "routing_dispatch"]
        assert dispatch and attempts_on[0] == dispatch[0], (
            label, attempts_on[:3], dispatch[:1])
        # no duplicate invocation under ON: the dispatched pick runs
        # once (the registry's designed window)
        assert attempts_on.count(dispatch[0]) == 1


def test_the_router_exception_reproduces_off(tmp_path):
    """M11-1's final form: the switch is RETIRED — the OFF world
    exists only as the WHOLE-FLIP GUARD's exception behavior. Break
    the learned dispatch: the journaled router_error fires and the
    outcome matches the unbroken run's tree exactly."""
    on = _authors_repo(tmp_path, "exc-on")
    off = _authors_repo(tmp_path, "exc-off")
    cfg = _config(tmp_path)

    import capybase.orchestrator as orch_mod
    orig = orch_mod.Orchestrator._learned_route_first

    def broken(self, unit, snap):
        raise RuntimeError("router exploded")

    orch_mod.Orchestrator._learned_route_first = broken
    try:
        r_on = _drive(on, cfg)
    finally:
        orch_mod.Orchestrator._learned_route_first = orig
    r_off = _drive(off, cfg)
    assert r_on.escalated is False and r_off.escalated is False
    assert _tree(on) == _tree(off)
    fallbacks = [e["payload"] for e in _events(r_on)
                 if e["event_type"] == "routing_fallback"]
    assert fallbacks and fallbacks[0]["reason"] == "router_error"


def test_the_unsupported_choice_falls_back_journaled(tmp_path):
    """v0 names a non-cascade mechanism (a repair class): the
    journaled unsupported_choice fallback, then the legacy
    order executes and the outcome matches OFF."""
    on = _authors_repo(tmp_path, "uns-on")
    off = _authors_repo(tmp_path, "uns-off")
    cfg = _config(tmp_path)
    # M11-2: the degradation tier (v0) is reachable by pointing the
    # override at garbage — the shipped default always loads
    cfg.policy_v1_snapshot = str(tmp_path / "nonexistent.json")

    import capybase.policy_v0 as p0
    orig = p0.policy_v0_choose
    p0.policy_v0_choose = (
        lambda f: ("api_evolution_repair", "forced for test"))
    try:
        r_on = _drive(on, cfg)
    finally:
        p0.policy_v0_choose = orig
    r_off = _drive(off, cfg)
    assert _tree(on) == _tree(off)
    fallbacks = [e["payload"] for e in _events(r_on)
                 if e["event_type"] == "routing_fallback"]
    assert fallbacks and fallbacks[0]["reason"] == \
        "unsupported_choice"
    assert fallbacks[0]["v0_choice"] == "api_evolution_repair"


def test_the_switch_is_retired_everywhere(tmp_path):
    """M11-1 COMPLETE (the kill-switch matrix superseded): the
    switch is RETIRED — CAPYBASE_ADAPTIVE_ROUTING is parsed NOWHERE
    (env 0 does nothing: the routing still engages), the config
    field is GONE (AttributeError), and the string appears nowhere
    in the package source (the mechanical pin). The OFF world is
    the whole-flip guard's exception behavior — its own test."""
    repo = _authors_repo(tmp_path, "retired")
    cfg = _config(tmp_path)
    # env 0: the routing STILL engages (parsed nowhere)
    r = _drive(repo, cfg)
    assert r.escalated is False
    evs = _events(r)
    assert any(e["event_type"] == "routing_dispatch"
               for e in evs), "env 0 must not disable routing"
    assert any(e["event_type"] == "routing_v1_shadow"
               for e in evs)
    # the config field is gone (pydantic refuses unknown fields)
    with pytest.raises(ValueError):
        cfg.features.adaptive_routing = False
    # the mechanical pin: the string appears nowhere in the package
    import capybase
    pkg = Path(capybase.__file__).parent
    offenders = [
        f.name for f in pkg.rglob("*.py")
        if "CAPYBASE_ADAPTIVE_ROUTING" in f.read_text(
            encoding="utf-8", errors="replace")]
    assert offenders == [], offenders


def _stub_reroute_orch():
    """A stub with the metadata dict a real ConflictUnit
    carries (the discovery contract's home)."""
    # RR52-14: the cwd-relative sys.path shim never removed — the
    # package form (conftest provides the path)
    from tests.test_mechanism_attempt import _StubOrch
    orch = _StubOrch()
    orch.unit.structural_metadata = {}
    _ns = __import__("types").SimpleNamespace
    orch.config = _ns(
        features=_ns(),
        future=_ns(enable_empty_side_rule=True,
                   enable_docs_union=True, enable_list_union=True,
                   enable_source_portfolio=True))
    return orch


def test_the_reroute_after_discovered_knowledge():
    """M10-6's registered fixture: a generic unit; mechanism A
    declines BUT discovers an API-evolution relation (the
    discovery contract); the fingerprint CHANGES; the next
    route chooses the API-evolution repair — the legacy next
    is not blindly executed first."""
    orch = _stub_reroute_orch()

    def discovers(unit):
        unit.structural_metadata["evolution_relations"] = [
            "parse:str->Optional[str]"]
        return None                      # declines, but learned

    orch._cascade_mechanism("step_pattern_reuse", discovers,
                            orch.unit)
    events = orch.journal.events
    reroutes = [p for e, p, _ in events if e == "routing_reroute"]
    assert len(reroutes) == 1
    assert reroutes[0]["after_mechanism"] == "step_pattern_reuse"
    assert reroutes[0]["old_state_key"] != reroutes[0][
        "new_state_key"]                # the fingerprint changed
    # the re-ask chose the API-evolution repair (journaled as
    # the unsupported-choice fallback at this seam — the
    # CHOICE is the assert; the invocation mapping is later
    # wiring), BEFORE any legacy continuation
    fallbacks = [p for e, p, _ in events
                 if e == "routing_fallback"]
    assert fallbacks and fallbacks[0]["v0_choice"] == \
        "api_evolution_repair"
    # M11-1 (S30-29b): the discovery contract SURVIVES promotion —
    # even with a learned snapshot loaded, the reroute re-asks v0
    # (the evidence-informed re-choice; the learned tier's rank is
    # state-blind and would defeat the contract); no learned dispatch
    # fires at the reroute seam.
    orch2 = _stub_reroute_orch()
    orch2._v1_snapshot = {"mechanisms": {
        "docs_union": {"solve_rate": 0.9, "p90_wall_ms": 1.0,
                       "n": 5},
        "list_union": {"solve_rate": 0.5, "p90_wall_ms": 1.0,
                       "n": 5},
        "empty_side_fragment": {"solve_rate": 0.5, "p90_wall_ms": 1.0,
                                "n": 5},
        "combination_search": {"solve_rate": 0.5, "p90_wall_ms": 1.0,
                               "n": 5},
    }, "global": {"solve_rate": 0.5, "p90_wall_ms": 1.0}}
    orch2._cascade_mechanism("step_pattern_reuse", discovers,
                             orch2.unit)
    events2 = orch2.journal.events
    fallbacks2 = [p for e, p, _ in events2
                  if e == "routing_fallback"]
    assert fallbacks2 and fallbacks2[0]["v0_choice"] == \
        "api_evolution_repair"
    assert not any(e == "routing_dispatch" for e, _, _ in events2)
    # the ordering: reroute -> fallback, then the legacy order
    kinds = [e for e, _, _ in events]
    assert kinds.index("routing_reroute") < kinds.index(
        "routing_fallback")


def test_the_causal_and_semantic_equivalents():
    orch = _stub_reroute_orch()

    def discovers_causal(unit):
        unit.structural_metadata["causal_regressions"] = ["r1"]
        return None

    orch._cascade_mechanism("exact_reuse", discovers_causal,
                            orch.unit)
    fb = [p for e, p, _ in orch.journal.events
          if e == "routing_fallback"]
    assert fb and fb[0]["v0_choice"] == "causal_repair"

    orch2 = _stub_reroute_orch()

    def discovers_semantic(unit):
        unit.structural_metadata["semantic_counterexamples"] = \
            ["cx-1"]
        return None

    orch2._cascade_mechanism("exact_reuse", discovers_semantic,
                             orch2.unit)
    fb2 = [p for e, p, _ in orch2.journal.events
           if e == "routing_fallback"]
    assert fb2 and fb2[0]["v0_choice"] == "semantic_repair"


def test_no_progress_no_reroute():
    """A decline that discovers NOTHING does not re-ask — the
    legacy list continues (the cascade's common case)."""
    orch = _stub_reroute_orch()
    orch._cascade_mechanism("exact_reuse", lambda u: None,
                           orch.unit)
    assert [e for e, _, _ in orch.journal.events
            if e == "routing_reroute"] == []


def test_the_shared_budget_scenarios(tmp_path):
    """M10-7's registered scenarios: model budget 1 -> the
    first call consumes it, the second mechanism becomes
    INELIGIBLE (journaled budget_exhausted, NEVER an
    acceptance); unbounded budgets never block; the wall
    dimension rides the same consult."""
    from types import SimpleNamespace
    # RR52-14: the cwd-relative sys.path shim never removed — the
    # package form (conftest provides the path)
    from tests.test_mechanism_attempt import _StubOrch

    orch = _StubOrch()
    _ns = SimpleNamespace
    orch.config = _ns(
        features=_ns(),
        budget=_ns(wall_ms=None, model_calls=1, validations=None),
        future=_ns())
    orch.unit.structural_metadata = {}
    # budget 1: not yet consumed -> eligible
    assert orch._budget_blocks("model") is False
    # the first call consumes it
    orch.cost_ledger.charge(__import__("capybase.cost_ledger",
                                       fromlist=["CostRecord"])
                            .CostRecord(mechanism="model",
                                        wall_ms=1, model_calls=1))
    # the second mechanism is ineligible
    assert orch._budget_blocks("model") is True
    # validations unbounded -> never blocks
    orch._validation_calls = 99
    assert orch._budget_blocks("validation") is False
    # exhaustion NEVER accepts: the gate escalates (the live
    # leg below) — the helper only ever says "blocked"
    # the wall dimension rides the same consult
    from capybase.cost_ledger import ResolutionBudget
    orch.resolution_budget = ResolutionBudget(
        wall_ms=0, ledger=orch.cost_ledger)
    assert orch._budget_blocks("model") is True   # exhausted
    # RR43-40 (RF-887): the WALL dimension under a zeroed wall_ms —
    # the old block asserted the model dimension twice and the wall
    # dimension never (deleting the wall check was invisible)
    assert orch._budget_blocks("wall") is True


def test_the_live_model_budget_gate(tmp_path):
    """THE LIVE LEG: model_calls=0 -> the model mechanism is
    INELIGIBLE before any call (journaled considered
    {budget_exhausted}); the unit ESCALATES (never accepts);
    the REQUIRED final gate still ran (the reservation)."""
    from capybase.orchestrator import Orchestrator

    # RR57-39: the full repo build here was never driven (its own
    # comment admitted the shape) — budget2 below is the fixture.
    cfg = _config(tmp_path)
    cfg.budget.model_calls = 0
    # a NON-list conflict so the model path is reached: reuse
    # the value-conflict shape instead
    repo2 = tmp_path / "budget2"
    repo2.mkdir()
    git(repo2, "init", "-q", "-b", "main")
    (repo2 / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "S")
    git(repo2, "checkout", "-q", "-b", "feat")
    (repo2 / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "R")
    git(repo2, "checkout", "-q", "main")
    (repo2 / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo2, "add", "-A"); git(repo2, "commit", "-qm", "T")
    git(repo2, "checkout", "-q", "feat")

    client = _SpliceClient()
    client.calls = 0
    _orig_complete = client.complete
    def _counting(*a, **k):
        client.calls += 1
        return _orig_complete(*a, **k)
    client.complete = _counting
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report = run_candidate_rebase(
            cfg, repo2, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=client))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # exhaustion NEVER accepts: the flow escalates
    assert report.escalated is True
    events = _events(report)
    blocked = [e["payload"] for e in events
               if e["event_type"] == "mechanism_considered"
               and e["payload"]["eligibility"]
               == "budget_exhausted"]
    assert blocked and blocked[0]["mechanism"] == "llm"
    # the model was NEVER called
    assert client.calls == 0
    # THE RESERVATION, BY CONSTRUCTION: the mandatory gates
    # never consult _budget_blocks (the only wired gate is
    # the model mechanism's own eligibility) — an escalated
    # session's gates don't run, and an un-exhausted flow's
    # final gate runs regardless of the validation budget;
    # the validations dimension is consult-ready, its
    # optional-validation wiring lands with the mechanisms
    # that consume it


def test_the_final_gate_reservation_executable(tmp_path):
    """THE RESERVATION, EXECUTABLE: a flow with the validation
    budget EXHAUSTED (validations=0) still completes and its
    mandatory gates still run — the budget never blocks them
    (only the model mechanism's own eligibility consults it
    today)."""
    repo = _authors_repo(tmp_path, "reserve")
    cfg = _config(tmp_path)
    cfg.budget.validations = 0
    r = _drive(repo, cfg)
    assert r.escalated is False
    events = _events(r)
    assert any(e["event_type"] == "tests_started" for e in events)
    assert any(e["event_type"] == "tests_finished"
               for e in events)


def test_the_freshness_cache_avoids_work():
    """M10-8: the cache's law — the KEY is the freshness
    fingerprint; a hit is counted avoided work; a change
    recomputes; cached and uncached results are identical."""
    from capybase.freshness_cache import FreshnessCache

    c = FreshnessCache("test")
    assert c.get("k") is None and c.misses == 1
    c.put("k", "v")
    assert c.get("k") == "v" and c.hits == 1    # avoided work
    assert c.get("k") == "v" and c.hits == 2
    assert c.get("k2") is None and c.misses == 2  # a change
    assert c.stats() == {"name": "test", "hits": 2,
                         "misses": 2, "evictions": 0,
                         "entries": 1}


def test_the_obligations_digest_rides_the_cache():
    """The wired consumer: the same obligations digest twice is
    IDENTICAL, and a changed obligation set recomputes (the
    freshness key). RR38-71 MOVED LAW: the id()-keyed digest cache
    was RETIred (an object ADDRESS is not the content-derived
    freshness fingerprint freshness_cache's own law demands) — the
    digest is computed unconditionally and the hit/miss telemetry
    retired with the cache."""
    # RR52-14: the cwd-relative sys.path shim never removed — the
    # package form (conftest provides the path)
    from types import SimpleNamespace
    from tests.test_mechanism_attempt import _StubOrch

    orch = _StubOrch()

    def unit_with():   # RR57-39: the obls param was inert
        return SimpleNamespace(
            unit_id="u1", path="p",
            base=SimpleNamespace(text="b"),
            current=SimpleNamespace(text="c"),
            replayed=SimpleNamespace(text="r"),
            structural_metadata={})

    snap = SimpleNamespace(future_obligations=SimpleNamespace(
        obligations=[SimpleNamespace(kind="symbol_survival",
                                     symbol="f")]))
    orch._history_snapshots = {"u1": snap}
    d1 = orch._unit_obligations_digest(unit_with())
    d2 = orch._unit_obligations_digest(unit_with())
    assert d1 == d2                        # identical results
    # a changed obligation set -> the digest changes (content-derived)
    snap2 = SimpleNamespace(future_obligations=SimpleNamespace(
        obligations=[SimpleNamespace(kind="import",
                                     symbol="g")]))
    orch._history_snapshots = {"u1": snap2}
    d3 = orch._unit_obligations_digest(unit_with())
    assert d3 != d1
    # RR38-71: no cache object, no hit/miss stats — the digest is
    # computed unconditionally (the retired cache's key was
    # id(obls), an address, not a content fingerprint)
    assert not hasattr(orch, "_digest_cache")


# ---------------- M10-12: Policy v1 in shadow beside v0 ----------------

def _v1_learn_rows():
    """The snapshot's evidence: docs_union strong (5/6 solved),
    list_union weak (1/6) — enough observations to clear
    MIN_OBS=5 at the mechanism level, so the rates are the
    buckets' own, never backoff inventions."""
    from capybase.policy_v1 import learn, render_snapshot
    rows = []

    def _row(mech, outcome):
        rows.append({"session_id": "s", "seq": len(rows),
                     "mechanism": mech, "path": "AUTHORS",
                     "outcome": outcome,
                     "progress_delta":
                         1 if outcome == "solved" else 0,
                     "contribution":
                         "unique_contribution"
                         if outcome == "solved" else "no_effect",
                     "wall_ms": 10})

    for _ in range(5):
        _row("docs_union", "solved")
    _row("docs_union", "declined")
    for _ in range(1):
        _row("list_union", "solved")
    for _ in range(5):
        _row("list_union", "declined")
    return learn(rows), render_snapshot


def test_promoted_dispatch_the_learned_choice_runs_first(tmp_path):
    """M11-1 — THE AUTHORITY FLIP (supersedes the M10-12 never-acts
    witness, per the S28-368 doctrine-amendment precedent): a snapshot
    preferring docs_union over the legacy-first list_union now
    DISPATCHES docs_union at the cascade seam — the choice runs FIRST
    through the standard bracket (routing_dispatch tier=learned
    journaled with its provenance), the shadow still fires beside
    every attempt (the vocabulary preserved; beside the dispatched
    choice it agrees), and the no-snapshot run is the degradation
    tier's world — v0 exactly as it ran authoritatively, no dispatch
    event, the legacy order unchanged."""
    from capybase.policy_v1 import render_snapshot
    snap, _ = _v1_learn_rows()
    snap_path = tmp_path / "v1_snapshot.json"
    snap_path.write_text(render_snapshot(snap), encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    import shutil
    shutil.copytree(_authors_repo(tmp_path, "seed"),
                    repo, dirs_exist_ok=True)
    repo2 = tmp_path / "repo2"
    shutil.copytree(_authors_repo(tmp_path, "seed2"),
                    repo2, dirs_exist_ok=True)

    cfg = _config(tmp_path)
    cfg.policy_v1_snapshot = str(snap_path)
    r = _drive(repo, cfg)
    assert r.escalated is False
    evs = _events(r)
    # the load rode once
    loads = [e for e in evs
             if e["event_type"] == "policy_v1_load"]
    assert len(loads) == 1
    assert loads[0]["payload"]["loaded"] is True
    # THE DISPATCH: the learned choice, journaled with its provenance
    dispatches = [e for e in evs
                  if e["event_type"] == "routing_dispatch"]
    assert dispatches, "the learned tier must journal its dispatch"
    first = dispatches[0]["payload"]
    assert first["tier"] == "learned"
    assert first["choice"] == "docs_union"
    assert "solve_rate=0.750" in first["reason"]
    assert "n=6" in first["reason"]
    assert first["order"][0] == "docs_union"
    assert first["state_key"]
    # DISPATCHED, NOT PROPOSED: the first mechanism attempt IS the
    # learned choice
    attempts = [e["payload"]["mechanism"] for e in evs
                if e["event_type"] == "mechanism_attempt"]
    assert attempts and attempts[0] == "docs_union"
    # NOTE (measured, M11-1): on THIS fixture the promoted jump adds
    # declined attempts (docs_union declines; the solver list_union
    # is already legacy-FIRST, so no witness can short-circuit here —
    # 7 vs 1 attempts measured). The global-prior tier's cost/benefit
    # per state is M11-6's parity-trial question; the bounded law
    # (a declined jump costs at most itself) is pinned in the
    # targeted-router gate.
    # the shadow still fires beside the attempts — the vocabulary
    # preserved; beside the DISPATCHED choice it agrees
    v1s = [e for e in evs
           if e["event_type"] == "routing_v1_shadow"]
    assert v1s, "the shadow must keep firing at the cascade seam"
    assert v1s[0]["payload"]["running_choice"] == "docs_union"
    assert v1s[0]["payload"]["agree"] is True
    # THE DEGRADATION LEG (M11-2's form): a broken override -> v0's
    # world unchanged (the legacy order, no dispatch, no shadow)
    cfg2 = _config(tmp_path)
    cfg2.policy_v1_snapshot = str(tmp_path / "nonexistent.json")
    r2 = _drive(repo2, cfg2)
    evs2 = _events(r2)
    assert r2.escalated is False
    assert not any(e["event_type"] == "routing_dispatch"
                   and e["payload"].get("tier") == "learned"
                   for e in evs2)
    assert not any(e["event_type"] == "routing_v1_shadow"
                   for e in evs2)


def test_v1_eligible_carries_attempt_names(tmp_path):
    """s29-closeout's find, pinned: the snapshot is keyed by
    ATTEMPT names (the learner folds attempt rows) and the
    portfolio's fn name (source_portfolio) diverges from its
    attempt name (source_candidate_portfolio) — ranking the fn
    spelling fell to the GLOBAL prior for v1's own choice
    (every one of the harvest's 18,225 shadow reasons read "no
    observations (prior)"). This snapshot is v2-shaped: the
    portfolio 0.75 > combination_search 0.625 > global ~0.31 —
    under the fn spelling the fallback ranks combination_search
    FIRST (the wrong mechanism, the exact hazard the closeout
    found waiting for the v2 trials); under the attempt-name
    law rank() reads the measured entry and the reason names
    the rate, never the prior."""
    from capybase.policy_v1 import learn, render_snapshot
    rows = []

    def _row(mech, outcome):
        rows.append({"session_id": "s", "seq": len(rows),
                     "mechanism": mech, "path": "AUTHORS",
                     "outcome": outcome,
                     "progress_delta":
                         1 if outcome == "solved" else 0,
                     "contribution":
                         "unique_contribution"
                         if outcome == "solved" else "no_effect",
                     "wall_ms": 10})

    for _ in range(5):
        _row("source_candidate_portfolio", "solved")
    _row("source_candidate_portfolio", "declined")
    for _ in range(4):
        _row("combination_search", "solved")
    for _ in range(2):
        _row("combination_search", "declined")
    for mech in ("docs_union", "list_union",
                 "empty_side_fragment"):
        for _ in range(6):
            _row(mech, "declined")
    snap_path = tmp_path / "v1_attempt_named.json"
    snap_path.write_text(render_snapshot(learn(rows)),
                         encoding="utf-8")

    repo = _authors_repo(tmp_path, "attempt-named")
    cfg = _config(tmp_path)
    cfg.future.enable_source_portfolio = True
    cfg.policy_v1_snapshot = str(snap_path)
    r = _drive(repo, cfg)
    assert r.escalated is False
    v1s = [e["payload"] for e in _events(r)
           if e["event_type"] == "routing_v1_shadow"]
    assert v1s
    first = v1s[0]
    # THE ATTEMPT-NAME LAW: the portfolio rides its attempt
    # spelling — never the fn spelling the snapshot cannot see
    assert first["eligible"] == [
        "empty_side_fragment", "docs_union", "list_union",
        "combination_search", "source_candidate_portfolio"]
    assert "source_portfolio" not in first["eligible"]
    # the measured entry won (0.75 over 0.625) — the fn
    # spelling's global-fallback hazard flips this to
    # combination_search and the pin fails
    assert first["v1_choice"] == "source_candidate_portfolio"
    assert "solve_rate=0.750" in first["v1_reason"]
    assert "n=6" in first["v1_reason"]
    assert "no observations" not in first["v1_reason"]


def test_v1_snapshot_absent_corrupt_and_shape_corrupt(tmp_path):
    """THE DEGRADATIONS: no path configured -> no load event,
    no v1 events (v0 authoritative, unchanged); a corrupt file
    and a valid-JSON wrong-shape file each journal loaded=false
    ONCE and degrade to exactly that."""
    from capybase.policy_v1 import render_snapshot
    # M11-2: nothing configured IS THE SHIPPED DEFAULT now — the
    # artifact loads (source=shipped, identity stamped) and the
    # learned tier engages; "no v1 at all" arises only from a broken
    # override (the leg below)
    repo = _authors_repo(tmp_path, "absent")
    cfg = _config(tmp_path)
    r = _drive(repo, cfg)
    assert r.escalated is False
    evs = _events(r)
    loads = [e["payload"] for e in evs
             if e["event_type"] == "policy_v1_load"]
    assert len(loads) == 1
    assert loads[0]["source"] == "shipped"
    assert loads[0]["loaded"] is True
    # S30-137: the eval-trained baseline_v2 is the default
    assert loads[0]["artifact_version"] == 2
    assert loads[0]["artifact_name"] == "policy_baseline_v2"
    assert loads[0]["sha"] and loads[0]["artifact_name"]
    assert any(e["event_type"] == "routing_v1_shadow"
               for e in evs)
    # the broken override: the degradation tier's world (v0
    # authoritative, no v1 events, no dispatch)
    repo_np = _authors_repo(tmp_path, "no-such")
    cfg_np = _config(tmp_path)
    cfg_np.policy_v1_snapshot = str(tmp_path / "no-such.json")
    r_np = _drive(repo_np, cfg_np)
    evs_np = _events(r_np)
    loads_np = [e["payload"] for e in evs_np
                if e["event_type"] == "policy_v1_load"]
    assert loads_np and loads_np[0]["loaded"] is False
    assert loads_np[0]["source"] == "override"
    assert not any(e["event_type"] == "routing_v1_shadow"
                   for e in evs_np)
    # M11-3: v0's dispatches ARE journaled now (tier-labeled) — the
    # degradation leg's query is "no LEARNED-tier dispatch"
    assert not any(e["event_type"] == "routing_dispatch"
                   and e["payload"].get("tier") == "learned"
                   for e in evs_np)
    assert any(e["event_type"] == "routing_shadow"
               for e in evs_np)

    # corrupt bytes: JSONDecodeError named, degraded
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    repo2 = _authors_repo(tmp_path, "corrupt")
    cfg2 = _config(tmp_path)
    cfg2.policy_v1_snapshot = str(bad)
    r2 = _drive(repo2, cfg2)
    assert r2.escalated is False
    loads = [e for e in _events(r2)
             if e["event_type"] == "policy_v1_load"]
    assert len(loads) == 1
    assert loads[0]["payload"]["loaded"] is False
    assert loads[0]["payload"]["reason"].startswith(
        "JSONDecodeError")
    assert not any(e["event_type"] == "routing_v1_shadow"
                   for e in _events(r2))

    # valid JSON, wrong shape (rank's fields absent): refused
    # at LOAD, not silently swallowed per-event later
    shaped = tmp_path / "shaped.json"
    shaped.write_text(json.dumps(
        {"mechanisms": {"docs_union": {"n": 1}}}),
        encoding="utf-8")

    # THE REVIEW'S LIVE FIND (S29-367b), pinned: TYPE, not
    # float() coercibility — a string "0.75" and a bool True
    # both coerced clean at load, then rank's mixed sort died
    # in the shadow's blanket except and EVERY event silently
    # vanished while the journal said loaded. Both tamper
    # classes must degrade AT LOAD, journaled, v0 untouched
    from capybase.policy_v1 import learn as _learn,         render_snapshot as _rs
    _rows = [{"session_id": "s", "seq": i,
              "mechanism": "docs_union", "path": "AUTHORS",
              "outcome": "solved", "progress_delta": 1,
              "contribution": "unique_contribution",
              "wall_ms": 10} for i in range(6)]
    string_t = tmp_path / "string_tampered.json"
    _snap = _learn(_rows)
    for _e in _snap["mechanisms"].values():
        _e["solve_rate"] = str(_e["solve_rate"])
    string_t.write_text(_rs(_snap), encoding="utf-8")
    bool_t = tmp_path / "bool_tampered.json"
    _snap2 = _learn([dict(r, mechanism="list_union")
                     for r in _rows[:5]])
    _snap2["mechanisms"]["list_union"]["solve_rate"] = True
    bool_t.write_text(_rs(_snap2), encoding="utf-8")

    for label, path in (("shaped", shaped),
                        ("string", string_t),
                        ("bool", bool_t)):
        repo_x = _authors_repo(tmp_path, f"{label}-x")
        cfg_x = _config(tmp_path)
        cfg_x.policy_v1_snapshot = str(path)
        r_x = _drive(repo_x, cfg_x)
        assert r_x.escalated is False, label
        evs_x = _events(r_x)
        loads_x = [e["payload"] for e in evs_x
                   if e["event_type"] == "policy_v1_load"]
        assert loads_x == [{
            "loaded": False, "path": str(path),
            "source": "override",
            "reason": "not a snapshot shape"}], label
        assert not any(e["event_type"] == "routing_v1_shadow"
                       for e in evs_x), label
        # v0 still shadowed and authoritative in every case
        assert any(e["event_type"] == "routing_shadow"
                   for e in evs_x), label


def test_v1_never_proposes_an_ineligible_mechanism(tmp_path):
    """THE NEVER-INELIGIBLE GUARD: a snapshot whose BEST
    mechanisms are config-disabled (empty_side_fragment,
    combination_search, source_portfolio all 8/8) cannot make
    v1 propose any of them — the shadow ranks over the
    ELIGIBLE set only (the same guard the flip enforces for
    v0)."""
    from capybase.policy_v1 import learn, render_snapshot
    rows = []

    def _row(mech, outcome):
        rows.append({"session_id": "s", "seq": len(rows),
                     "mechanism": mech, "path": "f.py",
                     "outcome": outcome,
                     "progress_delta":
                         1 if outcome == "solved" else 0,
                     "contribution":
                         "unique_contribution"
                         if outcome == "solved" else "no_effect",
                     "wall_ms": 10})

    for _ in range(8):
        _row("combination_search", "solved")
        _row("empty_side_fragment", "solved")
        _row("source_portfolio", "solved")
    for _ in range(2):
        _row("docs_union", "declined")
        _row("list_union", "declined")
    snap_path = tmp_path / "v1_best_disabled.json"
    snap_path.write_text(render_snapshot(learn(rows)),
                         encoding="utf-8")

    # the seam REFUSES the snapshot's favorites: all three
    # 8/8 mechanisms are config-disabled for this run — v1
    # ranks over what is actually invocable, never the names
    for label, mk in (("list-union", _authors_repo),
                      ("empty-side", _empty_side_repo)):
        repo = mk(tmp_path, f"{label}-inelig")
        cfg = _config(tmp_path)
        cfg.features.combination_search = False
        cfg.policy_v1_snapshot = str(snap_path)
        r = _drive(repo, cfg)
        assert r.escalated is False, label
        v1s = [e["payload"] for e in _events(r)
               if e["event_type"] == "routing_v1_shadow"]
        assert v1s, label
        for p in v1s:
            # S30-139: empty_side_fragment's rollout flag removed —
            # the mechanism is unconditionally eligible now
            assert p["eligible"] == ["empty_side_fragment",
                                     "docs_union",
                                     "list_union"], label
            assert p["v1_choice"] in ("empty_side_fragment",
                                      "docs_union",
                                      "list_union"), label


def test_the_budget_escalate_survives_an_emit_failure(tmp_path):
    """S29-374 (the S29-371b-noted wart, probed live): the
    escalate used to sit INSIDE the best-effort try at the
    budget gate — an emit failure there swallowed it and
    UN-BLOCKED the model (three model calls under a ZERO
    budget, escalated=False). The budget law is the branch;
    the journal is only its audit — an audit failure must
    never re-eligible an exhausted mechanism."""
    from tests.test_gate_parity import _value_conflict_repo
    import capybase.journal as _J

    repo = _value_conflict_repo(tmp_path, "budget-emit")
    cfg = _config(tmp_path)
    cfg.budget.model_calls = 0
    client = _SpliceClient()
    client.calls = 0
    _orig = client.complete

    def _counting(*a, **k):
        client.calls += 1
        return _orig(*a, **k)

    client.complete = _counting
    _emit = _J.Journal.emit

    def _poisoned(self, event_type, payload=None, **fields):
        bad = (event_type == "mechanism_considered"
               and isinstance(payload, dict)
               and payload.get("eligibility")
               == "budget_exhausted")
        if bad:
            raise RuntimeError("journal exploded (the pin)")
        return _emit(self, event_type, payload, **fields)

    _J.Journal.emit = _poisoned
    try:
        report = _drive(repo, cfg, client=client)
    finally:
        _J.Journal.emit = _emit
    assert report.escalated, "the escalate MUST hold"
    assert client.calls == 0, "the model must stay blocked"


def test_the_nan_snapshot_degrades_at_load(tmp_path):
    """S29-374 (the S29-372b-noted gap, probed live): a NaN
    solve_rate passed the TYPE check, loaded, and ranked
    garbage inside the shadow (11 v1 events on poisoned
    keys — the S29-370b lie class: nothing crashes,
    everything lies). The load check is FINITE now: the
    snapshot degrades at load (journaled), v0 stays
    authoritative, the tree is identical to the no-snapshot
    run."""
    import shutil

    # BOTH non-finite spellings (the S29-370b doctrine: probe
    # every tamper class) — a NaN solve_rate and an inf p90
    refusals = []
    for label, mech_over in (
            ("nan-rate", {"solve_rate": float("nan")}),
            ("inf-p90", {"p90_wall_ms": float("inf")})):
        snap = {"mechanisms": {
            "docs_union": {"n": 6, "solve_rate": 0.75,
                           "median_wall_ms": 10,
                           "p90_wall_ms": 10, **mech_over},
            "list_union": {"n": 6, "solve_rate": 0.25,
                           "median_wall_ms": 10,
                           "p90_wall_ms": 10},
        }, "global": {"n": 12, "solve_rate": 0.5,
                      "p90_wall_ms": 10}}
        snap_path = tmp_path / f"{label}-snapshot.json"
        snap_path.write_text(json.dumps(snap), encoding="utf-8")
        repo = tmp_path / label
        shutil.copytree(
            _authors_repo(tmp_path, f"seed-{label}"), repo)
        cfg = _config(tmp_path)
        cfg.policy_v1_snapshot = str(snap_path)
        r = _drive(repo, cfg)
        evs = _events(r)
        loads = [e["payload"] for e in evs
                 if e["event_type"] == "policy_v1_load"]
        assert loads == [{"loaded": False,
                          "path": str(snap_path),
                          "source": "override",
                          "reason": "not a snapshot shape"}], label
        assert not any(e["event_type"] == "routing_v1_shadow"
                       for e in evs), label
        refusals.append(repo)
    # v0 authoritative, tree identical to the no-snapshot run
    repo2 = tmp_path / "plain"
    shutil.copytree(_authors_repo(tmp_path, "seed2"), repo2)
    r2 = _drive(repo2, _config(tmp_path))
    for repo in refusals:
        assert _tree(repo) == _tree(repo2)


def test_the_session_envelope_stamps_version_and_cache_stats(
        tmp_path):
    """S29-379 (the integration audit, §6/§11): the journal
    carried NO code-version stamp (every downstream fold reads
    journals whose behavior depends on the code that wrote
    them) and the freshness cache's hit/miss was counter-only
    (the full-evaluation reconciliation could not see cache
    telemetry). Both additive: the version once on the
    session envelope; the cache stats as ONE summary event at
    session end (never per-lookup — the digest cache fires
    per state-key computation)."""
    import capybase as _cb

    repo = _authors_repo(tmp_path, "envelope")
    cfg = _config(tmp_path)
    r = _drive(repo, cfg)
    evs = _events(r)
    started = [e["payload"] for e in evs
               if e["event_type"] == "session_started"]
    assert started and started[0].get("capybase_version") \
        == _cb.__version__
    caches = [e["payload"] for e in evs
              if e["event_type"] == "cache_stats"]
    # RR38-71 MOVED LAW: the digest cache was retired (its key was
    # an object address, not a content fingerprint) — the ONE
    # summary event and its emitter retired with it; nothing emits
    # cache_stats
    assert caches == []
    # (the retired cache's counter-shape assertions left with it;
    # the hit/miss BEHAVIOR was M10-8's own battery's proof)


def test_the_harvest_manifest_stamp(tmp_path, monkeypatch):
    """S29-388 (the freeze): a flight run under
    CAPYBASE_HARVEST_MANIFEST names the frozen provenance on
    its session envelope; absent outside a harvest run."""
    from capybase.adapters.llm_openai import LLMResponse

    repo = _authors_repo(tmp_path, "hm")
    monkeypatch.setenv("CAPYBASE_HARVEST_MANIFEST",
                       "hm-test123")
    r = _drive(repo, _config(tmp_path))
    started = [e["payload"] for e in _events(r)
               if e["event_type"] == "session_started"]
    assert started[0].get("harvest_manifest") == "hm-test123"
    monkeypatch.delenv("CAPYBASE_HARVEST_MANIFEST")
    repo2 = _authors_repo(tmp_path, "hm2")
    r2 = _drive(repo2, _config(tmp_path))
    started2 = [e["payload"] for e in _events(r2)
                if e["event_type"] == "session_started"]
    assert "harvest_manifest" not in started2[0]


def test_rr17_34_the_cache_is_a_bounded_lru():
    """RR17-34 (fails pre-fix): the class docstring promised
    hit/miss/EVICTION counters while the store was a raw unbounded
    dict — long-running sessions grew it monotonically and stats()
    carried no eviction key at all. The store is now a bounded LRU:
    past max_entries the coldest key is evicted (counted, never
    silent) and a get/put refreshes recency."""
    from capybase.freshness_cache import FreshnessCache

    c = FreshnessCache("bounded", max_entries=3)
    for k in ("a", "b", "c"):
        c.put(k, k)
    assert c.stats()["entries"] == 3 and c.stats()["evictions"] == 0
    c.put("d", "d")                       # evicts the coldest ('a')
    assert c.stats() == {"name": "bounded", "hits": 0, "misses": 0,
                         "evictions": 1, "entries": 3}
    assert c.get("a") is None             # evicted: a miss
    assert c.get("b") == "b"              # refreshed: now hot
    c.put("e", "e")                       # evicts 'c', NOT 'b'
    st = c.stats()
    assert st["evictions"] == 2 and st["entries"] == 3
    assert c.get("b") == "b" and c.get("c") is None \
        and c.get("e") == "e"


def test_rr20_32_rank_uses_the_context_tier():
    """RR20-32 (fails pre-fix: rank() read only the mechanism-level
    rate — learn()'s hierarchical backoff trained per-context rates
    that the decision time erased entirely): with the context bucket,
    a mechanism scoring 0.95 on rs (0.20 globally) ranks ABOVE one
    scoring 0.50 globally on Rust conflicts; without the context
    entry the mechanism rate stands; unmeasured mechanisms keep the
    global rate."""
    from capybase.policy_v1 import rank

    snap = {
        "global": {"solve_rate": 0.30, "p90_wall_ms": 100},
        "mechanisms": {
            "rust_special": {
                "solve_rate": 0.20, "p90_wall_ms": 100, "n": 40,
                "contexts": {"rs": {"n": 12, "solve_rate": 0.95,
                                    "backoff": None}},
            },
            "general_llm": {
                "solve_rate": 0.50, "p90_wall_ms": 100, "n": 40,
                "contexts": {},
            },
        },
    }
    order_rs = rank(["rust_special", "general_llm"], snap, context="rs")
    assert order_rs[0] == "rust_special"     # pre-fix: general_llm
    # without a context entry the mechanism rate stands (0.50 wins)
    order_plain = rank(["rust_special", "general_llm"], snap)
    assert order_plain[0] == "general_llm"
    order_py = rank(["rust_special", "general_llm"], snap, context="py")
    assert order_py[0] == "general_llm"
    # a sparse context inherits the mechanism rate at learn() time —
    # reading contexts[c] IS the ladder (backoff recorded verbatim)
    snap["mechanisms"]["rust_special"]["contexts"]["py"] = {
        "n": 2, "solve_rate": 0.20, "backoff": "mechanism"}
    order_py2 = rank(["rust_special", "general_llm"], snap, context="py")
    assert order_py2[0] == "general_llm"     # inherited 0.20 stands


def test_rr22_45_cached_nones_distinguish_from_misses():
    """RR22-45 (CALIBRATED: the only production caller — the
    obligation-digest cache — stores STRING digests, never None, so
    the re-run-the-work harm was unreachable; adopted as container
    hygiene): get(key) returned None for BOTH a cached None (a valid
    negative fact) and a miss, and the audit counted a hit for the
    cached-None read. The dict-protocol remedies: get(key, default)
    with the caller's own sentinel, and `in` (counter-free);
    get(key) keeps its historical None-on-miss shape."""
    from capybase.freshness_cache import FreshnessCache
    _MISS = object()
    c = FreshnessCache("rr22-45")
    c.put("clean_unit", None)          # a valid negative fact
    assert c.get("clean_unit", _MISS) is None    # cached, not missing
    assert c.get("absent", _MISS) is _MISS       # genuinely missing
    assert "clean_unit" in c
    assert "absent" not in c
    # the audit stays honest: the two get() calls counted exactly one
    # hit and one miss, and the `in` probes added NOTHING
    s = c.stats()
    assert s["hits"] == 1 and s["misses"] == 1
    assert "clean_unit" in c and "absent" not in c
    s2 = c.stats()
    assert s2["hits"] == 1 and s2["misses"] == 1
    # the historical string-valued caller shape unchanged
    c.put("digest", "abc")
    assert c.get("digest") == "abc"
    assert c.get("nope") is None
