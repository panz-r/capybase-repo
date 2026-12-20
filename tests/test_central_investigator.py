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
    _unit_seed_v2,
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


class _NoneThenMoved:
    """A decision transport that refuses the evolved form until told to
    pick it: the first investigation over the seed finds nothing, and the
    next chooses."""

    def __init__(self):
        self.pick = False
        self.questions = []

    def __call__(self, url, body, headers, timeout):
        import json
        q = json.loads(body.decode("utf-8"))
        self.questions.append(q)
        q1 = q.get("questions", {}).get("q", {})
        crit = list(q1.get("criteria", {}))
        if "evolved form" in q1.get("instructions", ""):
            if self.pick:
                for o in crit:
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
            return {"choice": "NONE_OF_THE_ABOVE"}
        return {"choice": "moved_to_object"}


def test_an_empty_brief_is_not_memoized_over_the_registry(repo):
    """The class's own law: one unit's seed serves every unit with the
    same seed. Unit A investigated and found nothing, and its empty
    brief was memoized before the registry was consulted. A sibling then
    chose a correspondence for the seed — and A's retry still answered
    the memoized nothing, where a fresh unit answers the brief. The
    file-level seat stores non-empty briefs alone; the unit seat does
    too now."""
    transport = _NoneThenMoved()
    inv = CentralInvestigator(str(repo), _client(transport), journal=_Journal())
    assert inv.brief_for(_unit("u1")) == ""
    assert "u1" not in inv.unit_states
    transport.pick = True
    assert inv.brief_for(_unit("u2"))              # the sibling chooses
    assert ("src/old/factory.cpp", "Transform") in inv.registry
    again = inv.brief_for(_unit("u1"))
    assert again and "src/new/passes.cpp" in again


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
    # RR42-40: the old ternary (assert ... if hasattr(r2, "choice") else
    # True) asserted True unconditionally — DecisionOutcome carries the
    # choice at .answer.choice. The replay-determinism claim now binds.
    assert r1.ok and r2.ok
    assert r2.answer.choice == r1.answer.choice == "a"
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
    assert _unit_seed_v2(u).spelling == "Transform"
    # enclosing_symbol still wins when present
    u2 = _Unit(id="y", replayed=_Side("  f.x(t);\n"))
    u2.enclosing_symbol = "Parser::ParseKeyword"
    assert _unit_seed_v2(u2).spelling == "ParseKeyword"


def test_enclosing_symbol_seed_passes_the_sibling_guards():
    # The enclosing_symbol source must apply the same stoplist and
    # length guards its sibling seed sources apply — the extractor's
    # indent heuristic can hand it a bare `class C:` letter or a
    # commented-out `def` line, and this function's docstring says
    # keywords reject everywhere. A rejected enclosing symbol falls
    # through to the next source, it does not seed nothing.
    u = _Unit(id="x", replayed=_Side("  f.Transform(t);\n"))
    u.enclosing_symbol = "for"
    seed = _unit_seed_v2(u)
    assert seed is not None and seed.spelling == "Transform"
    assert seed.source != "structural_enclosing"
    u2 = _Unit(id="y", replayed=_Side("  f.Transform(t);\n"))
    u2.enclosing_symbol = "C"          # `class C:` single-letter shape
    seed2 = _unit_seed_v2(u2)
    assert seed2 is not None and seed2.source != "structural_enclosing"
    u3 = _Unit(id="z", replayed=_Side("  f.ParseKeyword(t);\n"))
    u3.enclosing_symbol = "Parser::ParseKeyword"
    assert _unit_seed_v2(u3).spelling == "ParseKeyword"   # real names pass


# --- fabric-shaped records + no-oracle ------------------------------------------------

def test_counterexample_record_id_names_the_subject():
    """Two units revising once under one strategy minted the same
    counterexample record id — the fabric's ingest keeps the FIRST
    observation per id and silently drops the second. The id carries
    the subject's path and symbol (the correspondence record's id
    already names both); the same subject re-observing stays one id.
    Two units of ONE file seeded by ONE symbol share path and symbol
    and count attempts per unit, so the unit's own id rides too."""
    from types import SimpleNamespace

    from capybase.investigation import _counterexample_record
    cx = SimpleNamespace(strategy_kind="moved_to_object", attempt_no=1,
                         failure_signals=["error: x"])
    rev = SimpleNamespace(changes=[1])
    a = _counterexample_record(cx, rev, path="src/a/w.cpp", symbol="Foo")
    b = _counterexample_record(cx, rev, path="src/b/y.cpp", symbol="Bar")
    assert a["id"] != b["id"]
    assert "src/a/w.cpp" in a["id"] and "Foo" in a["id"]
    assert a["id"] == _counterexample_record(
        cx, rev, path="src/a/w.cpp", symbol="Foo")["id"]
    # the collision the unit id answers: same file, same seed symbol,
    # same strategy, one attempt each — two DIFFERENT revision events
    hunk1 = _counterexample_record(cx, rev, path="src/a/w.cpp",
                                   symbol="Foo", unit_id="u1")
    hunk2 = _counterexample_record(cx, rev, path="src/a/w.cpp",
                                   symbol="Foo", unit_id="u2")
    assert hunk1["id"] != hunk2["id"]
    # one unit re-observing at its next attempt keeps distinct ids
    later = SimpleNamespace(strategy_kind="moved_to_object", attempt_no=2,
                            failure_signals=["error: x"])
    assert hunk1["id"] != _counterexample_record(
        later, rev, path="src/a/w.cpp", symbol="Foo", unit_id="u1")["id"]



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
    _key = ("src/old/factory.cpp", "Transform")   # RR34-24: the pair
    assert inv.investigations == 1 and _key in inv.registry
    rev = inv.revise(
        _unit("u1"), ["error: 'OptimizerPass::Transform' undeclared here"])
    assert rev is not None and rev.refuted_any
    assert _key not in inv.registry   # the dead entry is GONE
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
    from capybase.context_builder import SharedBuilderCore
    _attach_brief_advisory = SharedBuilderCore.attach_brief_advisory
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
    from capybase.investigation import seed_from_lines
    journal = _Journal()
    inv = CentralInvestigator(str(repo), None, journal=journal)
    u = _Unit(id="u1", path="src/old/factory.cpp",
              replayed=_Side("  x = f(a, b);\\n"))  # no def head
    # without the offer: the honest decline
    assert inv.brief_for(u) == ""
    # the residual's region text yields a symbol; the offer lands
    sym = seed_from_lines(
        ["void OptimizerPass::Transform(Token &t, int depth) {"],
        source="region_lines").spelling
    assert sym == "Transform"
    inv.offer_seed("src/old/factory.cpp", sym,
                   source="patch_map_residual", note="target_diverged")
    brief = inv.brief_for(u)
    assert "OBJECTIVE:" in brief            # QUEUED, not declined
    assert "src/new/passes.cpp" in brief


def test_the_seed_extractor_reads_constructor_declarations_only():
    from capybase.investigation import seed_from_lines
    assert seed_from_lines(
        ["void ConstructorSlot(int x) {"]).spelling == "ConstructorSlot"
    assert seed_from_lines(["x = f(1);", "y = g(2);"]) is None
    assert seed_from_lines([]) is None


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


def test_c3_symbol_window_and_the_no_filler_law():
    """S30-236: only side spans CONTAINING the symbol ride (an
    excerpt the symbol never touches is filler), versioned by replay
    role, with the honest no-occurrence fallback and the unresolved
    line closing the state."""
    from capybase.investigation import _unit_evidence_lines
    class S:
        def __init__(s, text): s.text = text
    class U:
        path = "x.cpp"; unit_id = "u"; language = "cpp"
        enclosing_symbol = ""; structural_metadata = {}
        replayed = S("h1\nh2\nh3\nh4\n  obj.Transform(a, b);\nl6\nl7")
        current = S("a\nb"); base = S("")
    lines = _unit_evidence_lines(U(), "Transform")
    rep = [l for l in lines if l.startswith("SOURCE AFTER")][0]
    assert "window around" in rep and "obj.Transform" in rep
    # the symbol-free side is DROPPED, not padded with its head
    assert not [l for l in lines if l.startswith("TARGET")]
    assert any(l.startswith("unresolved:") for l in lines)
    # no side contains the symbol -> the honest tagged fallback
    lines2 = _unit_evidence_lines(U(), "NoSuch")
    fb = [l for l in lines2 if l.startswith("SOURCE AFTER")][0]
    assert "no symbol occurrence; head shown" in fb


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
        reg = inv.registry.get(("src/old/factory.cpp", "Transform"))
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
    # (RR51-12: a hardcoded one-element tuple loop unwrapped — the
    # body runs identically once)
    assert cv.claim.obj.line is not None  # the '?' is gone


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
    assert "SOURCE AFTER" in strat_state             # unit evidence rides
    assert "unresolved:" in strat_state
    assert "already rejected as the evolved form" in strat_state
    assert "src/new/passes.cpp:1" in strat_state      # the rejected keys
    assert "retrievals already run:" in strat_state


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
    # the evidence after the framing carries the replayed window
    # (SOURCE AFTER — the S30-236 label) and, when the probes found
    # any, their findings
    tail = st.split("the REPLAYED side is the incoming evolution")[-1]
    assert "SOURCE AFTER" in tail


# --- S30-234: THE TYPED SEED ---------------------------------------------------

def test_the_role_matrix_the_critique_table():
    """One pin for the critique's whole table: keywords never seed,
    each real shape classifies to the role that decides what
    investigation it can support. (The rows re-create the trial's line
    shapes in synthetic text.)"""
    from capybase.investigation import (
        ROLE_CALL, ROLE_CONSTRUCTOR_INIT, ROLE_DEFINITION,
        ROLE_MEMBER_ACCESS, ROLE_QUALIFIED_REFERENCE, classify_line)
    M = [
        ("for (const auto &signal_ref : signal_bindings) {", None),
        ("if (!x) {", None),
        ("while (a < b) {", None),
        ("return foo(x);", None),
        # the definition family
        ("static void Transform(Token &t) {",
         ("Transform", ROLE_DEFINITION)),
        ("void OptimizerPass::Transform(Token &t, int depth) {",
         ("Transform", ROLE_DEFINITION)),
        ("class PassTurn(BaseTurn):",
         ("PassTurn", ROLE_DEFINITION)),
        ("def build_turn_table(round_kind):",
         ("build_turn_table", ROLE_DEFINITION)),
        # the qualified reference: the QUALIFIER is the entity
        ("JoinStage::EMIT_MATCH_ROWS,",
         ("JoinStage", ROLE_QUALIFIED_REFERENCE)),
        # the constructor declaration: the TYPE is the entity (the old
        # extractor was blinded by the ';')
        ("SampleWindow sampler(patterns);",
         ("SampleWindow", ROLE_CONSTRUCTOR_INIT)),
        # the member chain: the FINAL member, never the middle
        ("if (renderer.backend.lazy_layout) {",
         ("lazy_layout", ROLE_MEMBER_ACCESS)),
        ("state->getParser()->foo();",
         ("foo", ROLE_MEMBER_ACCESS)),
        # writing a member is not an unresolved use of it
        ("window.can_grow = !bounds.ClampTo(widget);",
         ("ClampTo", ROLE_MEMBER_ACCESS)),
        # bare calls seed WEAKLY (the S30-229 call-shape fallback)
        ("PassTurn(\"north_seat\"),", ("PassTurn", ROLE_CALL)),
    ]
    for line, want in M:
        got = classify_line(line)
        got = None if got is None else (got.spelling, got.syntactic_role)
        assert got == want, (line, got, want)


def test_typed_seed_and_queue_roundtrip(repo):
    from capybase.investigation import (
        ROLE_CONSTRUCTOR_INIT, _unit_seed)
    # the 0039 replayed shape (in synthetic text): the constructor
    # declaration seeds the TYPE (the old extractor returned '' — every
    # line ended in ';')
    u = _Unit(id="u39", path="src/optimizer/topn.cpp",
              replayed=_Side(
                  "SampleWindow sampler(patterns);\n"
                  "window.can_grow = !bounds.ClampTo(widget);\n"))
    seed = _unit_seed(u)
    assert seed is not None
    assert (seed.spelling, seed.syntactic_role) == (
        "SampleWindow", ROLE_CONSTRUCTOR_INIT)
    assert seed.source == "unit_replayed"
    # the 0039 for-loop block: keywords reject on BOTH sides -> decline
    u2 = _Unit(id="u39b", path="src/optimizer/topn.cpp",
               replayed=_Side("for (const auto &x : y) {\n"),
               current=_Side("for (const auto &z : w) {\n"))
    assert _unit_seed(u2) is None
    # the queue carries the type: role + related unresolved ride
    inv = CentralInvestigator(str(repo), None)
    inv.offer_seed("src/x.cpp", "JoinStage", source="patch_map_residual",
                   note="target_diverged", role="qualified_reference",
                   related_unresolved="target_diverged")
    entry = inv._queued_seed_entry("src/x.cpp")
    assert entry["role"] == "qualified_reference"
    assert entry["related_unresolved"] == "target_diverged"
    # a bare offer (no role) still works — the legacy callers' shape
    inv.offer_seed("src/y.cpp", "Plain", source="arity_pair")
    assert inv._queued_seed("src/y.cpp") == "Plain"


# --- S30-235: THE IDENTITY GATE + THE ACTIONABILITY GATE -----------------------

def test_identity_gate_closes_the_question_with_zero_asks(repo):
    """THE identity-gate LAW (the trial's EmptySlot shape, re-created
    here in synthetic text): a same-named definition that already
    exists unchanged in the base establishes NO evolution question —
    the result composes deterministically (zero asks, no MOVED_TO
    claim, no registry entry) and the brief says the conflict is
    elsewhere."""
    class Counting(PickMoved):
        def __init__(self):
            super().__init__()
            self.n = 0

        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode())
            self.n += 1
            q1 = q.get("questions", {}).get("q", {})
            crit = list(q1.get("criteria", {}))
            if "evolved form" in q1.get("instructions", ""):
                for o in crit:
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "STOP_INVESTIGATING"}

    import pathlib, tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "Scorekeep" / "Rounds").mkdir(parents=True)
    (d / "Scorekeep" / "Rounds" / "TurnSheet.py").write_text(
        "class PassTurn(BaseTurn):\n"
        "    # A turn in which the player takes no action at all.\n"
        "    def __init__(self, who):\n"
        "        self.who = who\n")
    t = Counting()
    inv = CentralInvestigator(str(d), _client(t), journal=_Journal())
    # the base side carries the SAME class definition the candidate
    # offers: the symbol exists unchanged — there is nothing to ask
    u = _Unit(id="uid1", path="Scorekeep/Rounds/TurnSheet.py",
              replayed=_Side("PassTurn(\"north_seat\"),\n"
                             "PassTurn(\"south_seat\"),\n"),
              current=_Side("old_turn_count = 1\n"),
              base=_Side("class PassTurn(BaseTurn):\n"
                         "    def __init__(self, who):\n"
                         "        self.who = who\n"))
    brief = inv.brief_for(u)
    assert t.n == 0, t.n                        # ZERO SystemOne asks
    assert "unchanged" in brief and "not an evolution" in brief
    assert "TurnSheet.py:1" in brief
    assert inv.registry.get("PassTurn") is None   # nothing moved
    moved = [c for h in inv.graph.hypotheses for c in h.claims
             if c.claim.predicate == "MOVED_TO"]
    assert not moved                             # no manufactured move
    ev = [p for _, p in inv.journal.events if "identity_site" in p]
    assert ev and ev[-1]["identity_site"]


def test_identity_gate_stays_open_when_a_candidate_is_new(repo):
    """A NEW signature (the candidate line is NOT in the base) means
    evolution is possible — the screen still asks. The registry still
    serves the real move."""
    t = PickMoved()
    inv = CentralInvestigator(str(repo), _client(t), journal=_Journal())
    u = _Unit(id="umove", path="src/old/factory.cpp",
              replayed=_Side("void OptimizerPass::Transform(Token &t) {\n"
                             "  old(t);\n}\n"),
              base=_Side("void TransformerFactory::Transform(Token &t) {\n"
                         "  old(t);\n}\n"))
    brief = inv.brief_for(u)
    assert t.questions                            # the screen asked
    assert "OBJECTIVE:" in brief                  # the move composes
    assert inv.registry.get(
        ("src/old/factory.cpp", "Transform")) is not None


def test_actionability_gate_declines_unanchored_tokens(repo):
    """A seed with NO unresolved anchor (no marker span, no residual,
    no signals) is an arbitrary token — the typed decline fires."""
    inv = CentralInvestigator(str(repo), _client(PickMoved()),
                              journal=_Journal())
    u = _Unit(id="ufree", path="src/old/factory.cpp",
              replayed=_Side("Transform(x);\n"))
    u.marker_span = None            # not a conflict unit at all
    brief = inv.brief_for(u)
    assert brief == ""
    declined = [p for _, p in inv.journal.events if p.get("declined")]
    assert declined[-1]["declined"] == "gate:no_unresolved_anchor"


def test_gate_uncertainty_rides_the_screen_state(repo):
    """The actionability gate's second question, visible on the wire:
    the state opens with the role-specific uncertainty — never 'find
    the evolved form of an arbitrary token'."""
    class Cap(PickMoved):
        def __init__(self):
            super().__init__()
            self.states = []

        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode())
            self.states.append(q.get("state", ""))
            return super().__call__(url, body, headers, timeout)

    t = Cap()
    inv = CentralInvestigator(str(repo), _client(t))
    inv.brief_for(_unit("uu1"))
    assert t.states
    assert any("uncertainty: where the evolved definition" in s
               for s in t.states if s)


# --- S30-236: NONE vs INSUFFICIENT + the probe-gated confirmation --------------

def test_screen_insufficient_is_not_a_rejection(repo):
    """The screen's third option: answering INSUFFICIENT_EVIDENCE
    leaves every candidate live (NONE is the grounded rejection;
    cannot-decide routes to acquisition without eliminating anyone)."""
    import json

    class InsufficientThenStop:
        def __init__(self):
            self.states, self.n = [], 0

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            self.states.append(q.get("state", "")); self.n += 1
            q1 = q["questions"]["q"]
            if "evolved form" in q1["instructions"]:
                assert "INSUFFICIENT_EVIDENCE" in q1["criteria"], (
                    "the insufficient option must be offered")
                return {"choice": "INSUFFICIENT_EVIDENCE"}
            return {"choice": "STOP_INVESTIGATING"}

    t = InsufficientThenStop()
    inv = CentralInvestigator(str(repo), _client(t), journal=_Journal())
    inv.brief_for(_unit("uins"))
    assert t.n == 2
    strat = t.states[1]
    assert "already rejected" not in strat     # NOBODY was rejected
    assert "retrievals already run:" in strat


def test_insufficient_candidates_are_reoffered_after_the_expansion(repo):
    """After INSUFFICIENT the undecided candidates stay live: the screen
    that follows the strategy round's expansion offers them beside the
    expansion's new sites. The expansion's sites land in `seen` — seeded
    from the first round's pool — so a pool REPLACED by the expansion's
    findings alone can never show the undecided candidates again; the
    symbol then ends unresolved, the rejection the cannot-decide note
    denies."""
    import json

    class InsufficientThenCalls:
        def __init__(self):
            self.screens = []

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            q1 = q["questions"]["q"]
            if "evolved form" in q1.get("instructions", ""):
                self.screens.append([
                    o for o in q1.get("criteria", {})
                    if o not in ("INSUFFICIENT_EVIDENCE",
                                 "NONE_OF_THE_ABOVE")])
                return {"choice": "INSUFFICIENT_EVIDENCE"}
            return {"choice": "SCAN_CALLS_IN_BODIES"}

    t = InsufficientThenCalls()
    inv = CentralInvestigator(str(repo), _client(t), journal=_Journal())
    inv.brief_for(_unit("uins2"))
    assert t.screens, "the screen asked"
    first = t.screens[0]
    assert "src/new/passes.cpp:1" in first
    assert "src/old/factory.cpp:1" in first
    assert len(t.screens) >= 2, (
        "a later screen must run after the strategy round's expansion")
    for key in first:
        assert key in t.screens[1], (
            f"the first round's candidate {key!r} is never offered again")


def test_confirmation_requires_new_probe_evidence(repo):
    """STAGE 2 ONLY WITH NEW EVIDENCE: with probe findings the claim
    confirmation asks and carries them; without findings the second
    ask is skipped (a second vote is not corroboration)."""
    import json, pathlib, tempfile

    class Flow:
        def __init__(self):
            self.claim_states, self.n = [], 0

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode()); self.n += 1
            q1 = q["questions"]["q"]
            if "evolved form" in q1["instructions"]:
                for o in q1["criteria"]:
                    if "new/passes" in o or "a.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            if "supported by the evidence" in q1["instructions"]:
                self.claim_states.append(q.get("state", ""))
                return {"choice": "SUPPORTED"}
            return {"choice": "STOP_INVESTIGATING"}

    # a repo with definitions but NO callers and NO old-form sites:
    # the probes find nothing -> the confirmation is skipped
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "a.cpp").write_text("void Transform(Token &t) {\n  old(t);\n}\n")
    t = Flow()
    inv = CentralInvestigator(str(d), _client(t))
    u = _Unit(id="unp", path="a.cpp",
              replayed=_Side("void Transform(Token &t) {\n  r(t);\n}\n"))
    inv.brief_for(u)
    assert t.n == 1, t.n                       # screen ONLY — no stage 2
    assert t.claim_states == []

    # SEAT_REPO has callers -> the probes find evidence -> stage 2
    # asks and their findings ride the claim state. RR53-12: this
    # fixture is a SAME-NAME move (Transform -> Transform), so the
    # migrated-callers probe SKIPS (it ran the identical expand as
    # count_old_sites_remaining under the opposite label — its hits
    # were pre-existing callers rendered as "new evidence" gating the
    # stage-2 ask); the remaining-sites probe carries the same sites
    # under the honest label, and THAT evidence gates the ask.
    t2 = Flow()
    inv2 = CentralInvestigator(str(repo), _client(t2))
    inv2.brief_for(_unit("up2"))
    assert t2.n == 2, t2.n
    assert any("probe count_old_sites_remaining" in st
               for st in t2.claim_states), t2.claim_states
    assert not any("probe find_migrated_callers" in st
                   for st in t2.claim_states), t2.claim_states


# --- S30-237: ACTIONS + THE EXPRESSION-ANCHORED START + VENDOR SCOPING ---------

def test_strategy_options_are_actions_only():
    """The strategy question offers exactly one kind of thing:
    executable retrieval actions (+ stop + insufficient). No
    hypothesis-style option mixes in."""
    import pathlib, tempfile
    from capybase.investigation import InvestigationLoop
    from capybase.search_expansion import SearchExpander
    d = pathlib.Path(tempfile.mkdtemp())
    loop = InvestigationLoop(None, SearchExpander(d))
    q = loop._strategy_question("Foo", [])
    body = q.to_body(model="m")
    crit = body["questions"]["q"]["criteria"]
    assert set(crit) == {
        "SCAN_TREE_DEFINITIONS", "SCAN_NEAR_NAMES",
        "SCAN_CALLS_IN_BODIES", "LIST_OLD_CALL_SITES",
        "SCAN_RECEIVER_DECLARATIONS", "SCAN_SAME_DATA_METHODS",
        "VERIFY_ABSENCE", "SCAN_MEMBER_DECLARATIONS",
        "STOP_INVESTIGATING", "INSUFFICIENT_EVIDENCE"}
    assert "retriev" in body["questions"]["q"]["instructions"]


def test_member_access_anchor_asks_acquisition_not_no_seed(repo):
    """duckdb-0002's law (the line re-created in synthetic text): the
    member-access shape (`renderer.backend.lazy_layout`) STARTS an
    investigation — the first question is which retrieval helps,
    options are the role's actions, and the chosen action's findings
    become the screen's candidates."""
    import json

    class Acquisition:
        def __init__(self):
            self.questions, self.n = [], 0

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            self.questions.append(q); self.n += 1
            q1 = q["questions"]["q"]
            if "retrieval action" in q1["instructions"]:
                assert "SCAN_RECEIVER_DECLARATIONS" in q1["criteria"]
                return {"choice": "SCAN_TREE_DEFINITIONS"}
            if "evolved form" in q1["instructions"]:
                for o in q1["criteria"]:
                    if o != "NONE_OF_THE_ABOVE" and (
                            o != "INSUFFICIENT_EVIDENCE"):
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "STOP_INVESTIGATING"}

    # a repo where the member exists as a real config field
    d = repo
    (d / "src" / "render_config.hpp").write_text(
        "struct RenderConfig {\n"
        "  bool lazy_layout = false;\n"
        "};\n", encoding="utf-8")
    t = Acquisition()
    inv = CentralInvestigator(str(d), _client(t))
    u = _Unit(id="u0002", path="src/peg/transformer.cpp",
              replayed=_Side(
                  "if (renderer.backend.lazy_layout) {\n"
                  "  return 0;\n}\n"))
    brief = inv.brief_for(u)
    assert t.n >= 1
    first = t.questions[0]["questions"]["q"]["instructions"]
    assert "retrieval action" in first              # NOT no_seed
    assert "lazy_layout" in first


def test_qualified_reference_presearch_is_deterministic(repo):
    """`JoinStage::EMIT_MATCH_ROWS` (the exhibit's shape, in synthetic
    text): the qualifier's definition is searched BEFORE any ask —
    found deterministically, zero SystemOne questions on the
    acquisition path."""
    (repo / "src" / "join_stage.hpp").write_text(
        "enum class JoinStage {\n"
        "  EMIT_MATCH_ROWS,\n"
        "  EAGER,\n"
        "};\n", encoding="utf-8")
    t = PickMoved()   # would answer anything; must never be asked
    inv = CentralInvestigator(str(repo), _client(t))
    u = _Unit(id="uq", path="src/peg/parser.cpp",
              replayed=_Side("JoinStage::EMIT_MATCH_ROWS,\n"))
    brief = inv.brief_for(u)
    assert t.questions == [], [q for q in t.questions]
    assert "join_stage.hpp" in brief or brief == "" or "JoinStage" in brief


def test_vendored_candidates_are_marked_and_ordered_last():
    """The jemalloc law: vendor code surfaces only after every
    non-vendored candidate, visibly marked."""
    import pathlib, tempfile
    from capybase.investigation import (
        InvestigationLoop, _site_marker)
    from capybase.search_expansion import SearchExpander
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "third_party" / "jemalloc").mkdir(parents=True)
    (d / "third_party" / "jemalloc" / "hook.c").write_text(
        "for (int for_each_hook_counter = 0; \\\n")
    (d / "src").mkdir()
    (d / "src" / "main.cpp").write_text("void Transform(Token &t) {\n}\n")
    assert _site_marker("third_party/jemalloc/hook.c") == "[vendored]"
    loop = InvestigationLoop(None, SearchExpander(d))
    from capybase.investigation import Correspondence
    cands = [Correspondence(symbol="T", repo_path=p, line=1,
                            line_text="x", chosen_by="deterministic")
             for p in ("third_party/jemalloc/hook.c", "src/main.cpp")]
    q = loop._screen_question("T", cands, [])
    keys = [o for o in q.options
            if o not in ("NONE_OF_THE_ABOVE", "INSUFFICIENT_EVIDENCE")]
    assert keys[0] == "src/main.cpp:1"              # non-vendored first
    body = q.to_body(model="m")
    desc = body["questions"]["q"]["criteria"][
        "third_party/jemalloc/hook.c:1"]
    assert desc.startswith("[vendored]")


# --- S30-239: THE REVIEW FIXES --------------------------------------------------

def test_review_fix_return_statement_is_not_a_definition(tmp_path):
    """`return Transform;` must not surface as a definition of
    Transform (the member-decl alternative's chunk matched the
    'return' keyword); the real member declaration still surfaces."""
    from capybase.search_expansion import (
        STRATEGY_MOVED_TO_OBJECT, SearchExpander)
    d = tmp_path
    (d / "a.cpp").write_text(
        "int compute() {\n  return Transform;\n}\n"
        "bool lazy_layout = false;\n")
    hits = SearchExpander(d).expand(STRATEGY_MOVED_TO_OBJECT,
                                    "Transform").hits
    assert hits == []                       # the return line is gone
    hits2 = SearchExpander(d).expand(STRATEGY_MOVED_TO_OBJECT,
                                     "lazy_layout").hits
    assert [h.anchor.line for h in hits2] == [4]


def test_review_fix_near_name_sees_declarations_and_members(tmp_path):
    """signature_compatible's alternatives are consumable near-name
    DECLARATIONS. RR24-60 EVOLVED (the pin froze the pre-law shape):
    a callable PROTOTYPE near-name is a candidate; an enum/class
    head and a member VARIABLE are NOT (non-callable — the repair
    ladder once substituted a variable into a call site); a bare
    call statement still is not."""
    from capybase.search_expansion import (
        STRATEGY_SIGNATURE_COMPATIBLE, SearchExpander)
    d = tmp_path
    (d / "a.cpp").write_text(
        "class Transfor {\n  int x;\n};\n"
        "bool Transform_ = false;\n"
        "Transform(a, b);\n"
        "int Transfor(int a, int b);\n")
    names = sorted(h.anchor.symbol for h in SearchExpander(d).expand(
        STRATEGY_SIGNATURE_COMPATIBLE, "Transform").hits)
    assert names == ["Transfor"]          # the callable prototype


def test_review_fix_stoplist_governs_heads_only():
    """`re.match(...)`, `obj.match(x)` are real member uses — they seed
    (weakly, gated downstream); `for (` and `return foo(x);` still
    reject outright."""
    from capybase.investigation import (
        ROLE_MEMBER_ACCESS, classify_line)
    for line in ("result = re.match(pattern, s)",
                 "if (obj.match(x)) {"):
        seed = classify_line(line)
        assert seed is not None and seed.spelling == "match"
        assert seed.syntactic_role == ROLE_MEMBER_ACCESS
    assert classify_line("for (const auto &x : y) {") is None
    assert classify_line("return foo(x);") is None


def test_qualified_reference_member_absent_asks_the_screen(repo):
    """The qualified-ref path the exhibits crashed on (S30-239's
    follow-up): the qualifier's declaration exists but the referenced
    member is ABSENT — evolution is possible, the declaration sites
    become the screen's candidates (a real question, asked)."""
    (repo / "src" / "join_stage.hpp").write_text(
        "enum class JoinStage {\n"
        "  EAGER,\n"
        "};\n", encoding="utf-8")
    t = PickMoved()
    inv = CentralInvestigator(str(repo), _client(t))
    u = _Unit(id="uq2", path="src/peg/parser.cpp",
              replayed=_Side("JoinStage::EMIT_MATCH_ROWS,\n"))
    inv.brief_for(u)
    assert t.questions, "the screen never asked"
    q1 = t.questions[0]["questions"]["q"]
    assert "evolved form" in q1["instructions"]
    assert any("join_stage.hpp" in o for o in q1["criteria"])


# --- S30-245: THE QUERY-QUALITY FIXES -------------------------------------------

def test_f1_path_roots_seed_the_item_not_the_syntax():
    from capybase.investigation import classify_line
    M = [
        ("use crate::grid::FrameSlots;",
         ("FrameSlots", "crate::grid::FrameSlots")),
        ("crate::layout::SpanMixer",
         ("SpanMixer", "crate::layout::SpanMixer")),
        ("self::foo::Bar", ("Bar", "self::foo::Bar")),
        ("super::Baz", ("Baz", "super::Baz")),
        ("crate::foo", ("foo", "crate::foo")),
        # non-root qualifiers unchanged — JoinStage is an ENTITY
        ("JoinStage::EMIT_MATCH_ROWS,",
         ("JoinStage", "EMIT_MATCH_ROWS")),
    ]
    for line, want in M:
        r = classify_line(line)
        assert r is not None and (r.spelling, r.member) == want, (
            line, r.spelling, r.member)


def test_f2_member_declaration_scan_and_absence_verdict(tmp_path):
    """The declaration-only scan finds fields, never uses; and
    VERIFY_ABSENCE runs for its verdict (present -> continue, absent ->
    the honest decline), its occurrences never seeding the screen."""
    from capybase.search_expansion import (
        STRATEGY_MEMBER_DECLARATION, SearchExpander)
    d = tmp_path
    (d / "a.cpp").write_text(
        "void audit(const TransitRoute &route) {\n"
        "  size_t n = route.stop_ids.size();\n"
        "}\n"
        "struct TransitRoute {\n"
        "  vector<stop_t> stop_ids;\n"
        "};\n")
    (d / "b.rs").write_text(
        "pub struct K {\n    values: Vec<u8>,\n}\n")
    hits = SearchExpander(d).expand(
        STRATEGY_MEMBER_DECLARATION, "stop_ids").hits
    assert [h.anchor.line for h in hits] == [5]        # the field ONLY
    hits2 = SearchExpander(d).expand(
        STRATEGY_MEMBER_DECLARATION, "values").hits
    assert [h.anchor.repo_path for h in hits2] == ["b.rs"]

    # absence -> the honest decline; presence -> continue (next action)
    class Rec:
        def __init__(s): s.questions = []
        def __call__(s, url, body, headers, timeout):
            import json
            q = json.loads(body.decode()); s.questions.append(q)
            q1 = q["questions"]["q"]
            if "retrieval action" in q1["instructions"]:
                return {"choice": "VERIFY_ABSENCE"}
            return {"choice": "STOP_INVESTIGATING"}
    t = Rec()
    inv = CentralInvestigator(str(d), _client(t), journal=_Journal())
    u = _Unit(id="uf2", path="a.cpp",
              replayed=_Side("x = obj.NoSuchMemberAnywhere;\n"))
    inv.brief_for(u)
    declined = [p for _, p in inv.journal.events if p.get("declined")]
    assert declined and declined[-1]["declined"] == "anchored:member_absent"


def test_f3_the_receiver_is_named():
    from capybase.investigation import classify_line, uncertainty_phrase
    r = classify_line(
        "if (renderer.backend.lazy_layout) {")
    assert r.receiver == "renderer.backend"
    u = uncertainty_phrase(r, r.spelling)
    assert "'renderer.backend'" in u
    r2 = classify_line(
        "for (const auto &stop_id : route.stop_ids) {")
    assert r2.receiver == "route"
    assert "'route'" in uncertainty_phrase(r2, r2.spelling)


def test_s31_2_crate_name_and_long_paths_seed_the_item():
    """S31-2 (S30-245's registered exclusion, closed): `std` is never the
    searchable entity (C++ namespace AND Rust crate — protobuf-0006 spent
    four asks on it); crate-name heads and >=3-segment paths seed the
    ITEM with the full chain as context. Two-segment local qualifiers
    keep the qualifier-entity reading."""
    from capybase.investigation import classify_line
    M = [
        ("std::string name;", ("string", "std::string")),
        ("std::grid::FrameSlots", ("FrameSlots", "std::grid::FrameSlots")),
        ("absl::strings::StrCat(a),", ("StrCat", "absl::strings::StrCat")),
        ("protobuf::io::ZeroCopyInputStream *in;",
         ("ZeroCopyInputStream", "protobuf::io::ZeroCopyInputStream")),
        # the container-head shape: searchable item, honest decline if the
        # tree has none — never a question about 'std'
        ("std::map<std::string, int> m;",
         ("map", "std::map<std::string, int>")),
        # the local two-segment reading is UNCHANGED
        ("JoinStage::EMIT_MATCH_ROWS,", ("JoinStage", "EMIT_MATCH_ROWS")),
    ]
    for line, want in M:
        r = classify_line(line)
        assert r is not None and (r.spelling, r.member) == want, (
            line, r and r.spelling, r and r.member)


def test_s31_3_receiver_type_resolves_deterministically():
    """S31-3: the member question names the receiver's declared TYPE —
    resolved from the file's own declaration lines, zero model calls.
    auto/absent declarations keep the S30-245 phrasing (never guessed)."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.investigation import (
        _unit_seed, resolve_receiver_type, uncertainty_phrase)

    def _u(worktree, cur, rep, span=(0, 0)):
        return ConflictUnit(
            session_id="s", step_index=1, path="t.cpp", language="cpp",
            conflict_type="UU", unit_id="t.cpp:1:0",
            unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text="x"),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=worktree, marker_span=span)

    # the duckdb-0011 shape (in synthetic text): a parameter declares
    # the receiver's type
    wt = ("void Plan(DepotState &depot,\n"
          "            const TransitRoute &route) {\n"
          "  for (const auto &stop_id : route.stop_ids) {\n"
          "}\n")
    u = _u(wt, "  for (const auto &stop_id : route.stop_ids) {\n",
           "  for (const auto &stop_id : route.stop_ids) {\n")
    seed = _unit_seed(u)
    assert seed is not None and seed.receiver == "route"
    assert seed.receiver_type, "the parameter declaration resolves"
    phrase = uncertainty_phrase(seed, seed.spelling)
    # RR51-12: the OR's second disjunct (bare name) is a strict
    # superset-match of the first — the strict phrasing law was
    # unasserted. The strict form is the sole leg now.
    assert "type 'TransitRoute'" in phrase, phrase
    assert resolve_receiver_type(seed, u) != ""

    # a python annotation resolves too
    from capybase.investigation import classify_line
    s2 = classify_line("    return device.cache.lazy_layout")
    s2.receiver = "device"
    u2 = _u("def f(device: RenderDevice):\n    pass\n",
            "x", "x")
    s2.receiver_type = resolve_receiver_type(s2, u2)
    assert s2.receiver_type == "RenderDevice"

    # auto: a textual dead end — empty, the question keeps the old phrase
    s3 = classify_line("  visit(route.stop_ids);")
    u3 = _u("auto &route = make_route();\n", "x", "x")
    assert resolve_receiver_type(s3, u3) == ""

    # chains (renderer.backend) resolve only the BASE — and only when
    # the base's own declaration is textual; here it is not: empty
    s4 = classify_line("  x = renderer.backend.lazy_layout;")
    u4 = _u("void f() {\n}\n", "x", "x")
    assert resolve_receiver_type(s4, u4) == ""


def test_s31_4_doubt_advisory_renders_the_leads(repo):
    """0113's composed-but-unrendered brief (reproduced offline in
    synthetic text: one screen decision choosing a real evolved site,
    the claim confirmation returning cannot-decide, and the ENTIRE
    evidence vanishing — brief_rendered FALSE). The doubt advisory
    now renders the sites as LEADS with the undecidable confirmation
    explicit; the graph stays honestly UNRESOLVED and the law carries:
    the doubt rides IN the brief, nothing is asserted or instructed."""
    import types
    from capybase.decisions import (
        DecisionOutcome, VERDICT_INSUFFICIENT_EVIDENCE)

    (repo / "src/include/grade").mkdir(parents=True, exist_ok=True)
    (repo / "src/include/grade/curve_library.hpp").write_text(
        "// h\n" * 22
        + "ToneCurve &PickToneCurve() {\n"
        + "  return tone_curve;\n}\n")
    (repo / "src/grade").mkdir(parents=True, exist_ok=True)
    (repo / "src/grade/other.cpp").write_text(
        "void f(CurveLibrary &lib) {\n"
        "  blend(lib.PickToneCurve());\n}\n")

    class _Client:
        ready = True

        def __init__(self):
            self.claims = 0

        def ask(self, question, unit_key="session"):
            if getattr(question, "kind", "") == "claim":
                self.claims += 1
                return DecisionOutcome(
                    ok=True, question=question,
                    answer=types.SimpleNamespace(
                        choice=VERDICT_INSUFFICIENT_EVIDENCE,
                        confidence=0.5))
            opts = list(question.options or [])
            meta = {"STOP_INVESTIGATING", "INSUFFICIENT_EVIDENCE",
                    "NONE_OF_THE_ABOVE", "NONE_MATCH"}
            pick = next((o for o in opts if o not in meta),
                        "moved_to_object")
            return DecisionOutcome(
                ok=True, question=question,
                answer=types.SimpleNamespace(choice=pick,
                                             confidence=0.8))

    client = _Client()
    journal = _Journal()
    inv = CentralInvestigator(str(repo), client, journal=journal)
    u = _Unit(id="s31x", path="src/grade/grade_core.cpp",
              replayed=_Side(
                  "  blend(table, library->PickToneCurve());\n"))
    brief = inv.brief_for(u)
    assert client.claims >= 1, "the confirmation ask must have run"
    assert "COULD NOT DECIDE" in brief
    assert "curve_library.hpp" in brief
    assert "leads" in brief
    # the law: the graph keeps the honest UNRESOLVED verdict — only the
    # RENDER changed, no claim was upgraded
    assert all("INSUFFICIENT_EVIDENCE" in h.describe()
               for h in inv.graph.hypotheses)
    ev = [p for (e, p) in journal.events
          if e == "semantic_investigation"]
    assert ev and ev[-1].get("brief_rendered") is True


def test_s31_5_generic_seeds_down_weighted():
    """S30-244's registration: generic member seeds (size/IsValid/values
    — hundreds of tree hits, screens that cannot discriminate) terminated
    brief-less. The down-weighting: a specific seed ANYWHERE in the sides
    beats an earlier generic; a generic is the fallback, never the
    preference; order within each class is line order."""
    from capybase.investigation import _unit_seed
    from tests.test_investigation_seat import _Side, _Unit

    # specific beats earlier generic (same side)
    u = _Unit(id="g1", path="a.cpp", replayed=_Side(
        "  x = options.size();\n"
        "  y = renderer.sort_mode;\n"))
    seed = _unit_seed(u)
    assert seed.spelling == "sort_mode"

    # all-generic side: the FIRST generic seeds (the honest fallback)
    u2 = _Unit(id="g2", path="a.cpp", replayed=_Side(
        "  x = options.size();\n"
        "  y = other.values();\n"))
    assert _unit_seed(u2).spelling == "size"

    # a specific CURRENT-side seed beats a generic replayed seed
    u3 = _Unit(id="g3", path="a.cpp",
               replayed=_Side("  x = options.size();\n"),
               current=_Side("  use(renderer.lazy_layout);\n"))
    assert _unit_seed(u3).spelling == "lazy_layout"


def test_rr_f09_symbol_scoped_wiring(repo, monkeypatch):
    """RR-F-09 wiring: the shared graph's synthesis/revision is scoped
    to each unit's own symbol at every site — brief_for passes its seed
    symbol, the primary and the every-other-unit revise calls pass the
    per-state symbol, and _compose's already-composed early return still
    runs the per-site arity claims (the old return dropped them).

    RR42-44: the old body COUNTED SUBSTRINGS (`src.count("symbol=symbol")
    == 3`, `rsrc.count("symbol=getattr(") == 2`) — a refactor reflow went
    red falsely while keeping the literal and passing a wrongly-computed
    symbol stayed green (RR42-34's shape). Now behavioral: two units with
    DIFFERENT seed symbols drive the real investigator over one shared
    graph, and the two real consumers (synthesize_from_graph,
    revise_strategy) are observed receiving each unit's OWN symbol."""
    import inspect
    import capybase.repair_strategy as rs
    from capybase import investigation as inv_mod

    seen_synth: list = []
    seen_revise: list = []
    real_synth, real_revise = rs.synthesize_from_graph, rs.revise_strategy

    def _synth(graph, *, symbol=None):
        seen_synth.append(symbol)
        return real_synth(graph, symbol=symbol)

    def _revise(strategy, revision, *, graph=None, symbol=None, **kw):
        seen_revise.append(symbol)
        return real_revise(strategy, revision, graph=graph, symbol=symbol,
                           **kw)

    monkeypatch.setattr(rs, "synthesize_from_graph", _synth)
    monkeypatch.setattr(rs, "revise_strategy", _revise)
    if hasattr(inv_mod, "revise_strategy"):
        monkeypatch.setattr(inv_mod, "revise_strategy", _revise)
    # a second, DIFFERENT symbol with its own repo evidence (a moved
    # Dispatch and its caller) so both units reach synthesis over the ONE
    # shared graph — the cross-symbol leak RR-F-09 exists to stop
    for rel, text in {
            "src/old/sched.cpp":
                "void Scheduler::Dispatch(Job &j) {\n  run(j);\n}\n",
            "src/new/sched2.cpp":
                "void Dispatcher::Dispatch(Job &j, int prio) {\n"
                "  run(j, prio);\n}\n",
            "src/caller/use2.cpp":
                "void go(Scheduler &s, Job &j) {\n  s.Dispatch(j);\n}\n",
    }.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    class PickBothMoves(PickMoved):
        # the evolved-form question picks EITHER symbol's moved target
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                for o in _q1.get("criteria", {}):
                    if ("src/new/passes.cpp" in o
                            or "src/new/sched2.cpp" in o):
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "moved_to_object"}

    inv = CentralInvestigator(str(repo), _client(PickBothMoves()),
                              journal=_Journal())
    u1 = _unit("u1")
    u2 = _unit("u2", path="src/old/sched.cpp", replayed=_Side(
        "void Dispatcher::Dispatch(Job &j, int prio) {\n"
        "  run(j, prio);\n}\n"))
    inv.brief_for(u1)
    inv.brief_for(u2)
    # brief_for: each unit's synthesis is scoped to its OWN seed symbol
    assert seen_synth == ["Transform", "Dispatch"], seen_synth
    # revise: the primary and every-other-unit re-renders carry each
    # state's OWN symbol (never the reviser's, never None)
    assert inv.unit_states["u2"].strategy is not None
    inv.revise(u1, ["error: 'OptimizerPass::Transform' undeclared here"],
               step=4)
    assert seen_revise == ["Transform", "Dispatch"], seen_revise

    csrc = inspect.getsource(inv_mod.CentralInvestigator._compose)
    i_arity = csrc.index("_arity_claims(symbol, chosen)")
    i_ret = csrc.index("return", i_arity)
    assert i_arity < i_ret, "the arity claims run BEFORE the early return"


def test_rr_f10_budget_zero_is_uncapped_not_never():
    """RR-F-10: fits' own convention — budget 0 means UNCAPPED — but the
    advisory's private '//4 > budget' check had no zero guard, so a
    context_window == 0 config dropped the brief 100% of the time in
    both hand-built sites (the merge window and the micro-patch)."""
    from capybase.context_builder import SharedBuilderCore
    base = "x" * 400
    out = SharedBuilderCore.attach_brief_advisory(
        base, "OBJECTIVE: adapt uses of Transform", token_budget=0)
    assert "SEMANTIC INVESTIGATION BRIEF (advisory" in out


def test_rr_f10_the_guard_uses_the_conservative_estimate():
    """RR-F-10's second half: the //4 underestimator (s27-83's removed
    arithmetic) let prompt+block exceed the budget by up to a third —
    the guard now uses estimate_tokens' //3 via fits. A combined prompt
    whose //4 fits but //3 does not must DROP."""
    from capybase.context_builder import SharedBuilderCore
    base = "y" * 400
    brief = "OBJECTIVE: adapt uses of Transform"
    # combined length ~480 chars: //4 = 120 <= 130 (the old check
    # attached — the overflow window), //3 = 160 > 130 (drops)
    assert (len(base) + 70 + len(brief)) // 4 <= 130
    out = SharedBuilderCore.attach_brief_advisory(
        base, brief, token_budget=130)
    assert out == base


def test_rr_f12_file_brief_cache_discipline(repo):
    """RR-F-12: brief_for_file cached EMPTY declines forever (a later
    seed could never re-ask) and revise never invalidated the file
    briefs (a pre-refutation brief served forever)."""
    journal = _Journal()
    inv = CentralInvestigator(str(repo), None, journal=journal)
    assert inv.brief_for_file("src/nowhere.cpp") == ""
    assert "src/nowhere.cpp" not in inv._file_briefs, (
        "an empty decline must not be cached")
    # the revise invalidation: a real state, a stale file brief, then a
    # refuting counterexample clears the file cache
    transport = PickMoved()
    inv2 = CentralInvestigator(str(repo), _client(transport),
                               journal=_Journal())
    inv2.brief_for(_unit("u1"))
    inv2._file_briefs["src/old/factory.cpp"] = "STALE PRE-REFUTATION"
    inv2.revise(_unit("u1"),
                ["error: 'OptimizerPass::Transform' undeclared here"],
                step=4)
    assert "src/old/factory.cpp" not in inv2._file_briefs


def test_rr_f24_revise_attempt_no_counts_revisions(monkeypatch):
    """RR-F-24: attempt_no was len(unit_states) — the count of tracked
    UNITS, wrong from the first revision whenever >1 unit is under
    investigation, and state.revisions never moved."""
    from types import SimpleNamespace as NS
    from capybase.investigation import CentralInvestigator

    inv = CentralInvestigator.__new__(CentralInvestigator)
    inv.unit_states = {"u1": NS(revisions=0, strategy=NS(kind="probe"),
                                symbol="s1"),
                       "u2": NS(revisions=0, strategy=NS(kind="probe"),
                                symbol="s2")}
    inv.graph = NS()
    inv._file_briefs = {}
    inv.recent_signals = {}
    inv.registry = {}
    inv.journal = None

    captured = []
    monkeypatch.setattr(
        "capybase.revision.claims_for_strategy",
        lambda s, g: [("a", "b")])
    monkeypatch.setattr(
        "capybase.revision.revise",
        lambda g, cx: captured.append(cx) or NS(
            successor_reentry=[], refuted_any=False, changes=[],
            missing_facts=[]))
    monkeypatch.setattr(
        "capybase.repair_strategy.revise_strategy",
        lambda s, r, **kw: NS(kind="probe2"))
    monkeypatch.setattr(
        "capybase.repair_strategy.render_brief", lambda s: "brief")

    unit = NS(unit_id="u1", path="f.py")
    inv.revise(unit, ["boom"])
    inv.revise(unit, ["boom again"])
    assert [c.attempt_no for c in captured] == [1, 2]
    assert inv.unit_states["u1"].revisions == 2
    # the OTHER unit's counter is untouched
    assert inv.unit_states["u2"].revisions == 0


def test_rr_f24_confirm_choice_survives_foreign_client(tmp_path):
    """RR-F-24: _confirm_choice called client.ask(q, unit_key=...)
    directly, missing ask_question's belt — a foreign client without
    the unit_key kwarg raised TypeError into the broad except and the
    confirmation was silently lost."""
    from types import SimpleNamespace as NS
    from capybase.investigation import InvestigationLoop

    class ForeignClient:
        ready = True

        def ask(self, q):        # NO unit_key kwarg
            return NS(ok=True, answer=NS(choice="SUPPORTED"))

    inv = InvestigationLoop(ForeignClient(), NS(root=tmp_path),
                            unit_key="u1")
    (tmp_path / "site.py").write_text("def moved():\n    pass\n")

    verdict = inv._confirm_choice(
        "src.py", "old_fn",
        NS(repo_path="site.py", line=1, line_text="def moved():",
           evolved_symbol="moved", chosen_by="x"),
        context_lines=[])
    assert verdict == "SUPPORTED"


def test_rr23_06_receiver_survives_later_shadow_tokens():
    """RR23-06 (fails pre-fix — both victims' receiver died to ""):
    the receiver was anchored via s.rfind(name), a raw reverse
    SUBSTRING search — a later token carrying the member name as a
    prefix (default_timeout_ms, active_status) or any later mention
    owned the cut, s[:cut] ended mid-word, the chain regex found
    nothing, and the receiver silently became "" (type-directed
    search expansion blinded, the report's NONE_MATCH scenario).
    The receiver now anchors to the actual ACCESS OPERATOR preceding
    the name."""
    from capybase.investigation import classify_line
    for line, want in [
            ("is_ready = session.active and active_status", "session"),
            ("if (connection.timeout_ms < default_timeout_ms) {",
             "connection"),
            ("x = renderer.backend.lazy_layout",
             "renderer.backend"),
            ("cfg.enabled = sanitize(cfg.enabled)", "cfg"),
    ]:
        seed = classify_line(line)
        assert seed is not None, line
        assert seed.receiver == want, (line, seed.receiver)
