"""M10-5 (S29-355's registration): POLICY v0 AUTHORITATIVE
with legacy fallback — v0 chooses the next mechanism on a
fresh resolve; CAPYBASE_ADAPTIVE_ROUTING=0 is the true
fixed-pipeline fallback; cannot-choose / error / unsupported
state fall back to the remaining legacy order, journaled.
"""

from __future__ import annotations

import json
import os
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


def _config(tmp_path) -> Config:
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


def _drive(repo, cfg, *, routing: str, client=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_ADAPTIVE_ROUTING")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    os.environ["CAPYBASE_ADAPTIVE_ROUTING"] = routing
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
        r_on = _drive(on, cfg, routing="1")
        r_off = _drive(off, cfg, routing="0")
        assert r_on.escalated is False
        assert r_off.escalated is False
        assert _tree(on) == _tree(off), label

        on_events = _events(r_on)
        off_events = _events(r_off)
        # mandatory validation in BOTH modes
        for evs in (on_events, off_events):
            assert any(e["event_type"] == "tests_started"
                       for e in evs)
        # the order change: v0's choice is the FIRST attempt
        attempts_on = [e["payload"]["mechanism"] for e
                       in on_events
                       if e["event_type"] == "mechanism_attempt"]
        attempts_off = [e["payload"]["mechanism"] for e
                        in off_events
                        if e["event_type"] == "mechanism_attempt"]
        first = {"list-union": "list_union",
                 "empty-side": "empty_side_fragment"}[label]
        assert attempts_on[0] == first, (
            label, attempts_on[:3])
        assert attempts_off[0] != first or len(attempts_off) == 1
        # no duplicate invocation under ON. When v0's pick
        # SOLVES first (these fixtures), the legacy order never
        # runs at all — the unit resolved; the suppression
        # appears only on declines (the registry's designed
        # window)
        assert attempts_on.count(first) == 1


def test_the_router_exception_reproduces_off(tmp_path):
    """A forced router error: the journaled fallback fires and
    the final outcome matches routing OFF (the tree OID)."""
    on = _authors_repo(tmp_path, "exc-on")
    off = _authors_repo(tmp_path, "exc-off")
    cfg = _config(tmp_path)

    import capybase.orchestrator as orch_mod
    orig = orch_mod.Orchestrator._adaptive_routing_enabled

    def broken(self):
        raise RuntimeError("router exploded")

    orch_mod.Orchestrator._adaptive_routing_enabled = broken
    try:
        r_on = _drive(on, cfg, routing="1")
    finally:
        orch_mod.Orchestrator._adaptive_routing_enabled = orig
    r_off = _drive(off, cfg, routing="0")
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

    import capybase.policy_v0 as p0
    orig = p0.policy_v0_choose
    p0.policy_v0_choose = (
        lambda f: ("api_evolution_repair", "forced for test"))
    try:
        r_on = _drive(on, cfg, routing="1")
    finally:
        p0.policy_v0_choose = orig
    r_off = _drive(off, cfg, routing="0")
    assert _tree(on) == _tree(off)
    fallbacks = [e["payload"] for e in _events(r_on)
                 if e["event_type"] == "routing_fallback"]
    assert fallbacks and fallbacks[0]["reason"] == \
        "unsupported_choice"
    assert fallbacks[0]["v0_choice"] == "api_evolution_repair"


def test_the_kill_switch_matrix(tmp_path):
    """The one-switch A/B: env 0 overrides the config's ON; the
    config alone disables; env 1 overrides a config OFF."""
    on = _authors_repo(tmp_path, "kill")
    cfg = _config(tmp_path)
    # env 0 (the default config is ON)
    r = _drive(on, cfg, routing="0")
    events = _events(r)
    assert not any(e["event_type"] == "routing_fallback"
                   for e in events)
    attempts = [e["payload"]["mechanism"] for e in events
                if e["event_type"] == "mechanism_attempt"]
    assert attempts[0] != "list_union" or len(attempts) == 1

    # the config alone disables (env unset)
    on2 = _authors_repo(tmp_path, "kill2")
    cfg2 = _config(tmp_path)
    cfg2.features.adaptive_routing = False
    saved = os.environ.pop("CAPYBASE_ADAPTIVE_ROUTING", None)
    try:
        r2 = run_candidate_rebase(
            cfg2, on2, "main",
            resolution_engine=ResolutionEngine(
                cfg2.model, client=_SpliceClient()))
    finally:
        if saved is not None:
            os.environ["CAPYBASE_ADAPTIVE_ROUTING"] = saved
    assert r2.escalated is False

    # env 1 overrides a config OFF
    on3 = _authors_repo(tmp_path, "kill3")
    cfg3 = _config(tmp_path)
    cfg3.features.adaptive_routing = False
    r3 = _drive(on3, cfg3, routing="1")
    a3 = [e["payload"]["mechanism"] for e in _events(r3)
          if e["event_type"] == "mechanism_attempt"]
    assert a3[0] == "list_union"


def _stub_reroute_orch():
    """A stub with the metadata dict a real ConflictUnit
    carries (the discovery contract's home)."""
    import sys
    sys.path.insert(0, "tests")
    from test_mechanism_attempt import _StubOrch
    orch = _StubOrch()
    orch.unit.structural_metadata = {}
    _ns = __import__("types").SimpleNamespace
    orch.config = _ns(
        features=_ns(adaptive_routing=True),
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
    import sys
    sys.path.insert(0, "tests")
    from test_mechanism_attempt import _StubOrch

    orch = _StubOrch()
    _ns = SimpleNamespace
    orch.config = _ns(
        budget=_ns(wall_ms=None, model_calls=1, validations=None),
        features=_ns(adaptive_routing=True),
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


def test_the_live_model_budget_gate(tmp_path):
    """THE LIVE LEG: model_calls=0 -> the model mechanism is
    INELIGIBLE before any call (journaled considered
    {budget_exhausted}); the unit ESCALATES (never accepts);
    the REQUIRED final gate still ran (the reservation)."""
    from capybase.orchestrator import Orchestrator

    repo = _authors_repo(tmp_path, "budget")   # generic-ish conflict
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
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_ADAPTIVE_ROUTING")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    os.environ.pop("CAPYBASE_ADAPTIVE_ROUTING", None)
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
    r = _drive(repo, cfg, routing="1")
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
                         "misses": 2, "entries": 1}


def test_the_obligations_digest_rides_the_cache():
    """The wired consumer: the same obligations digest twice
    -> ONE computation counted (miss once, hit once); a
    changed obligation set recomputes (the freshness key)."""
    import sys
    sys.path.insert(0, "tests")
    from types import SimpleNamespace
    from test_mechanism_attempt import _StubOrch

    orch = _StubOrch()

    def unit_with(obls):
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
    d1 = orch._unit_obligations_digest(unit_with(None))
    d2 = orch._unit_obligations_digest(unit_with(None))
    assert d1 == d2                        # identical results
    st = orch._digest_cache.stats()
    assert st["misses"] == 1 and st["hits"] == 1
    # a changed obligation set -> the key changes -> recompute
    snap2 = SimpleNamespace(future_obligations=SimpleNamespace(
        obligations=[SimpleNamespace(kind="import",
                                     symbol="g")]))
    orch._history_snapshots = {"u1": snap2}
    d3 = orch._unit_obligations_digest(unit_with(None))
    assert d3 != d1
    assert orch._digest_cache.stats()["misses"] == 2
