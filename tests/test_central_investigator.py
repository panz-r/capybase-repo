"""M15-8: the CENTRALIZED investigator — accumulated state across
units and attempts, the never-restart registry, replay determinism
(zero decision calls), fabric-shaped records, and no-oracle by
construction. All offline (stub transports, synthetic repos)."""

from __future__ import annotations

import pytest

from capybase.config import SystemOneConfig
from capybase.decisions import (
    CachedClient,
    SystemOneClient,
    TransportError,
)
from capybase.investigation import (
    CentralInvestigator,
    _seed_symbol_v2,
)
from tests.test_investigation_seat import (
    _Journal,
    _Side,
    _Unit,
    SEAT_REPO,
)


@pytest.fixture()
def repo(tmp_path):
    for rel, text in SEAT_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def _client(transport) -> SystemOneClient:
    return SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1), transport=transport)


class PickMoved:
    def __init__(self):
        self.questions = []

    def __call__(self, url, body, headers, timeout):
        import json
        q = json.loads(body.decode("utf-8"))
        self.questions.append(q)
        _q1 = q.get("questions", {}).get("q", {})
        crit = list(_q1.get("criteria", {}))
        if "evolved form" in _q1.get("instructions", ""):
            for o in crit:
                if "src/new/passes.cpp" in o:
                    return {"choice": o}
            return {"choice": "NONE_OF_THE_ABOVE"}
        return {"choice": "moved_to_object"}


def _unit(uid, path="src/old/factory.cpp", replayed=None):
    return _Unit(id=uid, path=path,
                 replayed=replayed or _Side(
                     "void OptimizerPass::Transform(Token &t, int depth) {\n"
                     "  evolve(t, depth);\n}\n"))


# --- the never-restart law -------------------------------------------------------

def test_second_unit_with_same_seed_hits_the_registry_zero_new_asks(repo):
    """Unit A investigates (decision asks); unit B shares the seed —
    the REGISTRY serves the accumulated correspondence: no new wire
    questions, no new scans, one shared brief."""
    transport = PickMoved()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(transport),
                              journal=journal)
    brief_a = inv.brief_for(_unit("u1"))
    asked_after_a = len(transport.questions)
    brief_b = inv.brief_for(_unit("u2"))
    assert brief_a and brief_b
    assert len(transport.questions) == asked_after_a   # ZERO new asks
    assert "src/new/passes.cpp" in brief_b
    assert inv.investigations == 1                      # one investigation
    ev = [p for _, p in journal.events
          if "registry_hit" in p]
    assert ev and ev[-1]["registry_hit"] is True


def test_registry_accumulates_only_chosen_correspondences(repo):
    """B-mode (no client): surfaced-but-unscreened correspondences do
    NOT enter the registry — accumulation requires a CHOICE."""
    journal = _Journal()
    inv = CentralInvestigator(str(repo), None, journal=journal)
    inv.brief_for(_unit("u1"))
    inv.brief_for(_unit("u2"))
    assert inv.investigations == 2   # nothing to serve from — reran


# --- the accumulation law: a failure revises EVERY unit ---------------------------

def test_counterexample_from_one_unit_revises_the_shared_graph(repo):
    transport = PickMoved()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(transport),
                              journal=journal)
    brief_a1 = inv.brief_for(_unit("u1"))
    brief_b1 = inv.brief_for(_unit("u2", path="src/caller/user.cpp"))
    assert "OBJECTIVE" in brief_a1 and "OBJECTIVE" in brief_b1
    # unit B's repair fails naming the migrated-to symbol
    rev = inv.revise(
        _unit("u2", path="src/caller/user.cpp"),
        ["error: 'OptimizerPass::Transform' undeclared here"], step=4)
    assert rev is not None and rev.refuted_any
    # unit A's NEXT brief reflects the shared revision (it re-serves
    # from unit_states — the accumulated briefs were re-rendered)
    assert "Do NOT reintroduce" in inv.unit_states["u1"].brief
    assert "Do NOT reintroduce" in inv.unit_states["u2"].brief


def test_revise_without_state_is_a_clean_noop(repo):
    inv = CentralInvestigator(str(repo), None)
    assert inv.revise(_unit("u1"), ["error: x"]) is None


# --- replay determinism (the zero-decisions law) ------------------------------------

def test_cached_client_replays_without_wire_calls():
    class Counting:
        def __init__(self):
            self.calls = 0

        def __call__(self, url, body, headers, timeout):
            self.calls += 1
            return {"choice": "a"}

    inner = _client(Counting())
    cached = CachedClient(inner)
    from capybase.decisions import DecisionQuestion
    q = DecisionQuestion(text="same", options=["a", "b"])
    r1 = cached.ask(q)
    r2 = cached.ask(q)
    assert r1.ok and r2.ok and r2.choice == r1.choice if hasattr(r2, "choice") else True
    assert cached.wire_calls == 1 and cached.cache_hits == 1


def test_cached_client_never_caches_errors():
    class Flaky:
        def __init__(self):
            self.calls = 0

        def __call__(self, url, body, headers, timeout):
            self.calls += 1
            if self.calls == 1:
                raise TransportError("connection: down")
            return {"choice": "a"}

    cached = CachedClient(_client(Flaky()))
    from capybase.decisions import DecisionQuestion
    q = DecisionQuestion(text="q", options=["a"])
    assert not cached.ask(q).ok          # the error
    assert cached.ask(q).ok              # NOT sticky — retried and won
    assert cached.wire_calls == 2


# --- the seed sources (S30-206 finding) ----------------------------------------------

def test_seed_falls_through_to_structural_signature():
    u = _Unit(id="x", replayed=_Side("  f.Transform(t);\n"))
    u.enclosing_symbol = ""
    u.structural_metadata = {
        "enclosing_node_signature": "void OptimizerPass::Transform(Token &t, int depth)"}
    assert _seed_symbol_v2(u) == "Transform"
    # enclosing_symbol still wins when present
    u2 = _Unit(id="y", replayed=_Side("  f.x(t);\n"))
    u2.enclosing_symbol = "Parser::ParseKeyword"
    assert _seed_symbol_v2(u2) == "ParseKeyword"


# --- fabric-shaped records + no-oracle ------------------------------------------------

def test_journal_events_carry_fabric_records(repo):
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(PickMoved()),
                              journal=journal)
    inv.brief_for(_unit("u1"))
    ev = next(p for _, p in journal.events
              if "fabric_records" in p)
    assert ev["fabric_records"]
    rec = ev["fabric_records"][0]
    assert rec["producer"] == "m15-investigator"
    assert rec["evidence_class"] == "DIRECT_OBSERVATION"
    assert rec["polarity"] == "SUPPORT"
    assert rec["id"].startswith("m15-corr-")
    rev = inv.revise(
        _unit("u1"), ["error: 'OptimizerPass::Transform' undeclared"])
    assert rev is not None
    ev2 = next(p for _, p in journal.events
               if p.get("refuted") is not None and "fabric_records" in p)
    assert ev2["fabric_records"][0]["polarity"] == "CONTRADICT"


def test_no_oracle_by_construction():
    """The investigator's constructor accepts ONLY a worktree root, a
    client, and a journal — there is no parameter through which oracle
    text or flight artifacts could enter (pinned structurally)."""
    import inspect
    sig = inspect.signature(CentralInvestigator.__init__)
    params = set(sig.parameters) - {"self"}
    assert params == {"worktree_root", "client", "journal"}


# --- review fix (S30-213): the registry must not outlive a refutation ----------

def test_refutation_invalidates_the_registry(repo):
    """The never-restart law must not outlive a refutation: unit A
    chooses a correspondence, a counterexample refutes it — a LATER
    unit with the same seed RE-INVESTIGATES (the registry entry was
    dropped) instead of being served the dead correspondence."""
    transport = PickMoved()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(transport),
                              journal=journal)
    inv.brief_for(_unit("u1"))
    assert inv.investigations == 1 and "Transform" in inv.registry
    rev = inv.revise(
        _unit("u1"), ["error: 'OptimizerPass::Transform' undeclared here"])
    assert rev is not None and rev.refuted_any
    assert "Transform" not in inv.registry   # the dead entry is GONE
    # a new unit with the same seed re-investigates honestly
    inv.brief_for(_unit("u3"))
    assert inv.investigations == 2


def test_cached_client_replays_the_same_answer_object():
    from capybase.decisions import DecisionQuestion

    class Once:
        calls = 0

        def __call__(self, url, body, headers, timeout):
            Once.calls += 1
            return {"choice": "a"}

    cached = CachedClient(_client(Once()))
    q = DecisionQuestion(text="same", options=["a", "b"])
    r1 = cached.ask(q)
    r2 = cached.ask(q)
    assert r1.ok and r2.ok
    assert r2 is r1                      # the cached outcome, verbatim
    assert r1.answer is not None and r1.answer.choice == "a"
    assert Once.calls == 1


# --- M15-10 wiring (the trial's find): hand-built sites get the seat too --------

def test_attach_brief_advisory_budget_guard():
    from capybase.investigation import _attach_brief_advisory
    base = "x" * 400
    brief = "OBJECTIVE: adapt uses of Transform"
    out = _attach_brief_advisory(base, brief, token_budget=10_000)
    assert "SEMANTIC INVESTIGATION BRIEF (advisory" in out
    assert out.startswith(base)                  # appended, not replaced
    # the budget guard: the brief DROPS before it blows the window
    tight = _attach_brief_advisory(base, brief, token_budget=90)
    assert tight == base                         # unchanged, task intact
    assert _attach_brief_advisory(base, "", 10_000) == base  # no brief


def test_brief_for_file_is_memoized_and_journaled(repo):
    transport = PickMoved()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(transport),
                              journal=journal)
    u1 = _unit("u1")
    u2 = _unit("u2", path="src/caller/user.cpp")
    b1 = inv.brief_for_file("src/old/factory.cpp", u1, site="context_merge")
    asked = len(transport.questions)
    b1_again = inv.brief_for_file("src/old/factory.cpp", u2,
                                  site="context_merge")
    assert b1 == b1_again
    assert len(transport.questions) == asked     # memoized per path
    ev = [p for _, p in journal.events if p.get("site") == "context_merge"]
    assert ev and ev[0]["file_level"] is True
    # a path whose unit declined serves "" (and never journals a brief)
    assert inv.brief_for_file("nowhere.cpp", None) == ""


# --- S30-219: the mechanism-bracket integration (no parallel stat system) -------

def test_seat_methods_dispatch_through_the_mechanism_bracket(repo):
    """The unit seat and the merge consult ride _cascade_mechanism —
    the same funnel/metrics/harvest machinery as every mechanism. A
    brief produced maps to the bracket's SOLVED (the mechanism
    informed); no brief maps to None/DECLINED."""
    import types
    from capybase.orchestrator import Orchestrator as _RO

    class FakeInv(CentralInvestigator):
        pass

    inv = CentralInvestigator(str(repo), _client(PickMoved()))
    calls = []

    def fake_cascade(name, fn, unit):
        calls.append(name)
        return fn(unit)

    self_obj = types.SimpleNamespace(
        _m15_investigator=inv, _cascade_mechanism=fake_cascade,
        step=1)
    u = _unit("u1")
    brief = _RO._m15_unit_brief(self_obj, u)
    assert "OBJECTIVE:" in brief or brief == ""
    assert calls == ["semantic_investigation"]
    # memoized: the second consult serves from state, NO new dispatch
    _RO._m15_unit_brief(self_obj, u)
    assert calls == ["semantic_investigation"]
    # the merge consult under its own name
    _RO._m15_merge_brief(self_obj, "src/old/factory.cpp", u)
    assert calls[-1] == "semantic_investigation_merge"
    # no investigator -> clean empty, no dispatch
    bare = types.SimpleNamespace(
        _m15_investigator=None, _cascade_mechanism=fake_cascade)
    assert _RO._m15_unit_brief(bare, u) == ""


def test_the_orchestrator_wiring_actually_constructs_the_central_investigator():
    """THE S30-219 regression pin: the flag-on construction path sets
    _m15_investigator (the S30-212 seat replacement silently no-op'd —
    the retry hook and merge site referenced an attribute nothing set,
    so they never fired live). Structural: the source contains the
    construction, the closure delegates, and no _m15_cache remains."""
    import inspect
    import capybase.orchestrator as om
    src = inspect.getsource(om)
    assert "self._m15_investigator = CentralInvestigator(" in src
    assert "return self._m15_unit_brief(unit)" in src
    assert "_m15_cache" not in src


# --- S30-227 F1b/F1c/F2: the seed queue end-to-end -------------------------------

def test_residual_seed_answers_the_no_seed_decline(repo):
    """THE trial-1 blocker shape: a file whose unit extracts NO seed,
    with a residual offer queued — the seat investigates from the
    offered symbol instead of declining."""
    from capybase.investigation import symbol_from_lines
    journal = _Journal()
    inv = CentralInvestigator(str(repo), None, journal=journal)
    u = _Unit(id="u1", path="src/old/factory.cpp",
              replayed=_Side("  x = f(a, b);\\n"))  # no def head
    # without the offer: the honest decline
    assert inv.brief_for(u) == ""
    # the residual's region text yields a symbol; the offer lands
    sym = symbol_from_lines(
        ["void OptimizerPass::Transform(Token &t, int depth) {"])
    assert sym == "Transform"
    inv.offer_seed("src/old/factory.cpp", sym,
                   source="patch_map_residual", note="target_diverged")
    brief = inv.brief_for(u)
    assert "OBJECTIVE:" in brief            # QUEUED, not declined
    assert "src/new/passes.cpp" in brief


def test_symbol_from_lines_uses_the_fixed_regex():
    from capybase.investigation import symbol_from_lines
    assert symbol_from_lines(
        ["void ConstructorSlot(int x) {"]) == "ConstructorSlot"
    assert symbol_from_lines(["x = f(1);", "y = g(2);"]) == ""
    assert symbol_from_lines([]) == ""


def test_offer_seed_is_idempotent_and_file_scoped(repo):
    inv = CentralInvestigator(str(repo), None)
    inv.offer_seed("a.cpp", "Foo", source="patch_map_residual")
    inv.offer_seed("a.cpp", "Foo", source="patch_map_residual")  # dup
    inv.offer_seed("a.cpp", "Bar", source="arity_pair")
    inv.offer_seed("b.cpp", "Baz", source="arity_pair")
    assert [(e["symbol"], e["source"]) for e in inv.seed_queue["a.cpp"]] == (
        [("Foo", "patch_map_residual"), ("Bar", "arity_pair")])
    assert inv._queued_seed("b.cpp") == "Baz"


def test_queue_seeded_brief_for_file_without_a_unit(repo):
    """The merge site consults brief_for_file possibly with NO seed
    unit — a queued seed still produces the file brief."""
    journal = _Journal()
    inv = CentralInvestigator(str(repo), None, journal=journal)
    inv.offer_seed("src/old/factory.cpp", "Transform",
                   source="patch_map_residual")
    brief = inv.brief_for_file("src/old/factory.cpp", None,
                               site="context_merge")
    assert "OBJECTIVE:" in brief


def test_queue_seeded_revision_loop_end_to_end(repo):
    """F2: seed -> brief -> a naming counterexample -> the revised
    brief (the loop trial-1 never got to exercise)."""
    transport = PickMoved()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(transport),
                              journal=journal)
    inv.offer_seed("src/old/factory.cpp", "Transform",
                   source="patch_map_residual")
    u = _Unit(id="u1", path="src/old/factory.cpp",
              replayed=_Side("  x = f(a, b);\\n"))  # no def head
    brief0 = inv.brief_for(u)
    assert "OBJECTIVE:" in brief0
    rev = inv.revise(
        u, ["error: 'OptimizerPass::Transform' undeclared here"])
    assert rev is not None and rev.refuted_any
    assert "Do NOT reintroduce" in inv.unit_states["u1"].brief


# --- S30-231: the query-usefulness changes (C1-C5) -----------------------------

def test_c1_c4_framing_and_site_markers_ride_the_questions():
    import pathlib, tempfile
    from capybase.investigation import InvestigationLoop, Correspondence
    from capybase.search_expansion import SearchExpander
    d = pathlib.Path(tempfile.mkdtemp()); (d / "src").mkdir()
    (d / "src" / "a.cpp").write_text("void A::T(int x) {\n}\n")
    (d / "src" / "b.hpp").write_text("void B::T(int x) {\n}\n")
    loop = InvestigationLoop(None, SearchExpander(d))
    corrs = [Correspondence(symbol="T", repo_path=str(p.relative_to(d)),
                            line=1, line_text="void X::T(int x) {",
                            chosen_by="deterministic")
             for p in [(d / "src" / "a.cpp"), (d / "src" / "b.hpp")]]
    q = loop._screen_question("T", corrs, [])
    body = q.to_body(model="m")
    assert "the REPLAYED side is the incoming evolution" in body["state"]
    crit = body["questions"]["q"]["criteria"]
    assert any(v.startswith("[header]") for v in crit.values())
    assert any(v.startswith("[impl]") for v in crit.values())
    q2 = loop._strategy_question("T", [])
    assert "REPLAYED side is the incoming" in q2.to_body(model="m")["state"]


def test_c3_symbol_window_when_use_beyond_head():
    from capybase.investigation import _unit_evidence_lines
    class S:
        def __init__(s, text): s.text = text
    class U:
        path = "x.cpp"; unit_id = "u"; language = "cpp"
        enclosing_symbol = ""; structural_metadata = {}
        replayed = S("h1\nh2\nh3\nh4\n  obj.Transform(a, b);\nl6\nl7\nl8\nl9")
        current = S("a\nb"); base = S("")
    lines = _unit_evidence_lines(U(), "Transform")
    rep = [l for l in lines if l.startswith("REPLAYED")][0]
    assert "(window)" in rep and "obj.Transform" in rep
    # head remains the fallback when the symbol is absent
    lines2 = _unit_evidence_lines(U(), "NoSuch")
    assert "(head)" in [l for l in lines2 if l.startswith("REPLAYED")][0]


def test_c2_recent_signals_ride_after_revision(repo):
    journal = _Journal()
    inv = CentralInvestigator(str(repo), _client(PickMoved()),
                              journal=journal)
    u = _unit("u1")
    inv.brief_for(u)
    inv.revise(u, ["error: 'OptimizerPass::Transform' undeclared here",
                   "error: second signal"])
    assert inv.recent_signals.get("src/old/factory.cpp") == (
        ["error: 'OptimizerPass::Transform' undeclared here",
         "error: second signal"])
    # and a NEW unit on the same path carries them into its next state
    class Recording(PickMoved):
        def __init__(self):
            self.states = []
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode())
            self.states.append(q.get("state", ""))
            return super().__call__(url, body, headers, timeout)
    from tests.test_investigation_seat import _Unit as _U, _Side as _S
    # a LATER unit with the SAME symbol: the revision's naming signal
    # refuted the claim and invalidated the registry entry (the
    # never-restart re-entry path), so the screen re-fires — and its
    # state must now carry the recorded signals.
    inv2_unit = _U(id="u9", path="src/old/factory.cpp",
                   replayed=_S("void OptimizerPass::Transform(Token &t) {\n"
                               "  old(t);\n}\n"))
    rec = Recording()
    inv.client = _client(rec)
    inv.brief_for(inv2_unit)
    assert any("recent failure evidence" in s and "undeclared" in s
               for s in rec.states), rec.states[:2]


def test_c5_confirmation_gates_all_three_verdicts(repo):
    """SUPPORTED -> confirmed/registry/SUPPORTED; INSUFFICIENT ->
    doubted/registry/INSUFFICIENT; CONTRADICTED -> no registry/
    INSUFFICIENT-with-source. Two asks each; the anchor line rides."""
    from tests.test_investigation_seat import _Unit as _U, _Side as _S
    def run(verdict):
        class T:
            def __init__(self): self.n = 0
            def __call__(self, url, body, headers, timeout):
                import json
                q = json.loads(body.decode()); self.n += 1
                _q1 = q.get("questions", {}).get("q", {})
                if "evolved form" in _q1.get("instructions", ""):
                    for o in _q1.get("criteria", {}):
                        if "src/new/passes.cpp" in o:
                            return {"choice": o}
                    return {"choice": "NONE_OF_THE_ABOVE"}
                return {"choice": verdict}
        t = T()
        inv = CentralInvestigator(str(repo), _client(t))
        u = _U(id="u1", path="src/old/factory.cpp",
               replayed=_S("void OptimizerPass::Transform(Token &t, int depth) {\n}\n"))
        brief = inv.brief_for(u)
        reg = inv.registry.get("Transform")
        cv = [c for h in inv.unit_states["u1"].graph.hypotheses
              for c in h.claims if c.claim.predicate == "MOVED_TO"][0]
        return t.n, reg, cv, brief
    n, reg, cv, brief = run("SUPPORTED")
    assert n == 2 and reg and cv.verdict == "SUPPORTED"
    assert cv.source == "decision:claim_confirmation"
    n, reg, cv, brief = run("INSUFFICIENT_EVIDENCE")
    assert n == 2 and reg and cv.verdict == "INSUFFICIENT_EVIDENCE"
    assert cv.source == "decision"
    n, reg, cv, brief = run("CONTRADICTED")
    assert n == 2 and reg is None
    assert cv.verdict == "INSUFFICIENT_EVIDENCE"
    assert cv.source == "decision:contradicted"
    for cvl in (cv,):
        assert cvl.claim.obj.line is not None  # the '?' is gone


def test_c6_strategy_question_carries_evidence_and_rejections(repo):
    """S30-232: the strategy chooser was flying blind (framing +
    already-tried only). After a NONE answer it now sees the unit
    evidence AND the candidate keys just rejected as the evolved
    form."""
    import json

    class NoneThenStop:
        def __init__(self):
            self.states = []
            self.n = 0

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            self.states.append(q.get("state", ""))
            self.n += 1
            crit = list(q["questions"]["q"]["criteria"])
            if "evolved form" in q["questions"]["q"]["instructions"]:
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "STOP_INVESTIGATING"}

    t = NoneThenStop()
    inv = CentralInvestigator(str(repo), _client(t))
    u = _unit("u1")
    inv.brief_for(u)
    assert t.n >= 2, t.n
    strat_state = t.states[1]
    assert "REPLAYED side" in strat_state            # unit evidence rides
    assert "already rejected as the evolved form" in strat_state
    assert "src/new/passes.cpp:1" in strat_state      # the rejected keys
    assert "already tried:" in strat_state


def test_c7_claim_question_state_defines_the_replayed_tag(repo):
    """S30-232: the claim confirmation's evidence uses the 'REPLAYED
    side' tag — the one question that never defined it. The framing
    now rides its state (between the CLAIM line and the evidence)."""
    import json

    class Capture:
        def __init__(self):
            self.claim_states = []

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            q1 = q["questions"]["q"]
            if "supported by the evidence" in q1["instructions"]:
                self.claim_states.append(q.get("state", ""))
                return {"choice": "INSUFFICIENT_EVIDENCE"}
            crit = list(q1.get("criteria", {}))
            if "evolved form" in q1.get("instructions", ""):
                for o in crit:
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "STOP_INVESTIGATING"}

    t = Capture()
    inv = CentralInvestigator(str(repo), _client(t))
    inv.brief_for(_unit("u1"))
    assert t.claim_states, "no claim question fired"
    st = t.claim_states[0]
    assert st.startswith("CLAIM:")
    assert "the REPLAYED side is the incoming evolution" in st
    assert st.index("CLAIM:") < st.index("REPLAYED side is the incoming")
    assert "REPLAYED side" in st.split(
        "the REPLAYED side is the incoming evolution")[-1]
