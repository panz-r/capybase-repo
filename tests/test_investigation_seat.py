"""M15-5 FIRST LIVE MILESTONE: the resolve-seat wiring — offline pins.

The seat laws pinned here: FLAG-OFF IS BYTE-IDENTICAL (the A/B/C A/B
arms), the brief is ADVISORY prompt data rendered beside the
commit-intent section, one investigation per unit (memoized), the
journal event carries the audit trail, and every fault degrades to ""
(the prompt unchanged).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from capybase.conflict_model import ContextBundle
from capybase.context_builder import ResolveContextBuilder
from capybase.decisions import SystemOneClient
from capybase.config import SystemOneConfig
from capybase.investigation import _seed_symbol, investigation_seat
from capybase.resolution_engine import build_resolve_prompt


@dataclass
class _Side:
    text: str = ""


@dataclass
class _Unit:
    path: str = "src/old/factory.cpp"
    replayed: _Side = field(default_factory=_Side)
    current: _Side = field(default_factory=_Side)
    base: _Side = field(default_factory=_Side)
    id: str = "u1"
    language: str = "cpp"
    original_worktree_text: str = ""
    marker_span: tuple = (0, 2)
    structural_metadata: dict = field(default_factory=dict)
    unit_kind: str = "code"
    enclosing_symbol: str = ""


SEAT_REPO = {
    "src/old/factory.cpp":
        "void TransformerFactory::Transform(Token &t) {\n  old(t);\n}\n",
    "src/new/passes.cpp":
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n",
    "src/caller/user.cpp":
        "void run(TransformerFactory &f, Token &t) {\n  f.Transform(t);\n}\n",
}


@pytest.fixture()
def repo(tmp_path):
    for rel, text in SEAT_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def _unit_with_move():
    return _Unit(replayed=_Side(
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n"))


# --- the seed -----------------------------------------------------------------

def test_seed_symbol_takes_the_replayed_definition():
    assert _seed_symbol(_unit_with_move()) == "Transform"


def test_seed_roles_member_calls_seed_weakly_short_names_reject():
    """S30-234's law change, pinned: a member call (`f.Transform(t);`)
    now seeds WEAKLY (role member_access — the critique's table: a
    member call is an investigateable relationship; the old blanket
    `;`-skip blinded the extractor to constructor declarations too).
    Bare short names and keyword lines still reject outright."""
    from capybase.investigation import (
        ROLE_MEMBER_ACCESS, _unit_seed)
    u = _Unit(replayed=_Side("  f.Transform(t);\n"),
              current=_Side("void real_def(int x) {\n}\n"))
    seed = _unit_seed(u)
    assert seed is not None and seed.spelling == "Transform"
    assert seed.syntactic_role == ROLE_MEMBER_ACCESS
    assert _seed_symbol(_Unit(replayed=_Side("x;"))) == ""
    assert _seed_symbol(_Unit(replayed=_Side("for (int i = 0; i < n; i++) {"))) == ""


# --- the seat ------------------------------------------------------------------

class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))


def test_seat_b_mode_produces_brief_and_journals(repo):
    journal = _Journal()
    brief = investigation_seat(_unit_with_move(), str(repo),
                               client=None, journal=journal, step=3)
    # B-mode (no endpoint): the moved definition is surfaced; the
    # strategy synthesizes from deterministic evidence
    assert "OBJECTIVE:" in brief
    assert "src/new/passes.cpp" in brief
    assert len(journal.events) == 1
    ev, payload = journal.events[0]
    assert ev == "semantic_investigation"
    assert payload["mode"] == "b_mode"
    assert payload["symbol"] == "Transform"
    assert payload["strategy_kind"] in ("ADAPT_CALLSITE",
                                        "COORDINATED_LOCAL_REPAIR",
                                        "PROPAGATE_SIGNATURE")
    assert payload["brief_rendered"] is True
    assert payload["subject_path"] == "src/old/factory.cpp"


def test_seat_is_memoized_once_per_unit(repo):
    calls = {"n": 0}

    class CountingJournal(_Journal):
        def emit(self, *a, **kw):
            calls["n"] += 1
            super().emit(*a, **kw)

    cache: dict = {}
    j = CountingJournal()
    u = _unit_with_move()
    b1 = investigation_seat(u, str(repo), client=None, journal=j,
                            cache=cache)
    b2 = investigation_seat(u, str(repo), client=None, journal=j,
                            cache=cache)
    assert b1 == b2 and b1 != ""
    assert calls["n"] == 1  # the second call hit the cache


def test_seat_no_seed_returns_empty_with_a_decline_event(repo):
    """The observability rule: a declining seat SAYS SO (a silent
    decline is indistinguishable from a broken seat in the field)."""
    journal = _Journal()
    brief = investigation_seat(_Unit(replayed=_Side("x;")), str(repo),
                               journal=journal)
    assert brief == ""
    assert len(journal.events) == 1
    ev, payload = journal.events[0]
    assert ev == "semantic_investigation"
    assert payload["declined"] == "no_seed"


def test_seat_uses_the_enclosing_symbol_seed_first(repo):
    u = _Unit(replayed=_Side("  f.Transform(t);\n"))  # no def head
    u.enclosing_symbol = "Parser::ParseKeyword"
    journal = _Journal()
    brief = investigation_seat(u, str(repo), journal=journal)
    ev = journal.events[0][1]
    assert ev["symbol"] == "ParseKeyword"  # bare segment seeds the scan


def test_seat_decision_mode_uses_the_client(repo):
    class PickMoved:
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                for o in _q1.get("criteria", {}):
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "moved_to_object"}

    client = SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1), transport=PickMoved())
    journal = _Journal()
    brief = investigation_seat(_unit_with_move(), str(repo), client=client,
                              journal=journal)
    assert "OBJECTIVE:" in brief
    assert journal.events[0][1]["mode"] == "decision"
    # the canonical-initials flow: ONE well-informed screen ask (the
    # candidate set is already real; no blind strategy question)
    assert journal.events[0][1]["decisions_ok"] >= 1


def test_seat_bad_worktree_degrades_to_empty(tmp_path):
    # an empty tree: no correspondences -> UNKNOWN -> no brief, but the
    # journal still records the honest investigation
    (tmp_path / "src").mkdir()
    journal = _Journal()
    brief = investigation_seat(_unit_with_move(), str(tmp_path),
                               journal=journal)
    assert brief == ""
    assert journal.events[0][1]["brief_rendered"] is False


# --- the prompt rendering --------------------------------------------------------

def _bundle(brief: str) -> ContextBundle:
    return ContextBundle(primary_text="ctx", investigation_brief=brief)


def _real_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="src/old/factory.cpp",
        unit_id="u1", language="cpp",
        base=ConflictSide(label="BASE", text="base"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="void f() {\n}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=(
            "void OptimizerPass::Transform(Token &t, int depth) {\n}\n")),
        original_worktree_text="a\nb\nc\n", marker_span=(0, 2))


def test_prompt_renders_the_brief_as_advisory_data():
    unit = _real_unit()
    prompt_with = build_resolve_prompt(unit, _bundle(
        "OBJECTIVE: Adapt uses of Transform\nPROPOSALS: ..."))
    assert "OBJECTIVE: Adapt uses of Transform" in prompt_with
    # ordering: the brief is prompt DATA (inside the data block, before
    # the output contract), never appended after the rules
    assert prompt_with.index("OBJECTIVE: Adapt uses") < prompt_with.index(
        "REPLAYED_COMMIT_SIDE")


def test_prompt_without_brief_is_byte_identical():
    unit = _real_unit()
    a = build_resolve_prompt(unit, _bundle(""))
    from capybase.conflict_model import ContextBundle as CB
    b = build_resolve_prompt(unit, CB(primary_text="ctx"))
    assert a == b


def test_builder_wires_the_investigator_best_effort(repo):
    unit = _unit_with_move()
    unit.original_worktree_text = "line\nline\nline\n"
    boom = RuntimeError("endpoint on fire")

    def _investigator(u):
        raise boom

    def _ok(u):
        return "OBJECTIVE: x"

    built_boom = ResolveContextBuilder(2, investigator=_investigator).build(unit)
    assert built_boom.investigation_brief == ""  # never fatal
    built_ok = ResolveContextBuilder(2, investigator=_ok).build(unit)
    assert built_ok.investigation_brief == "OBJECTIVE: x"
    plain = ResolveContextBuilder(2).build(unit)
    assert plain.investigation_brief == ""


def test_feature_flag_defaults_on_graduated():
    """The zero-flags law (2026-11-17): accepted mechanisms default
    ON — the flag's lifetime was the initial trial runs only. The
    env stays as the demonstrated-pressing-need kill switch (=0),
    never as an arming requirement."""
    from capybase.config import Config
    assert Config().features.semantic_investigation is True


# --- review fix (S30-207): the memoization key -----------------------------------

def test_cache_prefers_real_unit_id_and_skips_cache_without_one(repo):
    """Real ConflictUnits carry unit_id (not id); a bare id(unit)
    fallback is FORBIDDEN (CPython reuses ids after GC — a later unit
    could inherit a dead unit's brief). Units without a stable id skip
    the cache entirely: correctness over memoization."""
    class Both:
        unit_id = "real-1"
        id = "wrong-1"
        path = "src/old/factory.cpp"
        replayed = _Side("void OptimizerPass::Transform(Token &t, int depth) {\n}\n")
        enclosing_symbol = ""

    class Neither:
        path = "src/old/factory.cpp"
        replayed = _Side("void OptimizerPass::Transform(Token &t, int depth) {\n}\n")
        enclosing_symbol = ""

    cache: dict = {}
    journal = _Journal()
    investigation_seat(Both(), str(repo), journal=journal, cache=cache)
    assert "real-1" in cache and "wrong-1" not in cache
    cache2: dict = {}
    investigation_seat(Neither(), str(repo), journal=_Journal(),
                       cache=cache2)
    # no stable id -> investigated (journal fired) but nothing cached
    assert cache2 == {}


# --- M15-7: the CEGIS-retry wiring ----------------------------------------------

def test_retry_flow_serves_the_revised_brief(repo):
    """THE retry wiring: attempt 0 investigates and caches state; the
    failed attempt's messages revise the graph+strategy; the NEXT seat
    call (the retry's context build) serves the REVISED brief from the
    memoized cache — UNKNOWN-with-refusal, materially different."""
    from capybase.investigation import SeatState, investigation_seat_revise
    journal = _Journal()
    cache: dict = {}
    u = _unit_with_move()
    brief0 = investigation_seat(u, str(repo), journal=journal, cache=cache)
    assert "OBJECTIVE:" in brief0
    state = next(iter(cache.values()))
    assert isinstance(state, SeatState) and state.strategy is not None
    kind0 = state.strategy.kind

    rev = investigation_seat_revise(
        u, ["error: 'OptimizerPass::Transform' is not a member of 'Pass'"],
        cache, journal=journal, step=2)
    assert rev is not None and rev.refuted_any
    assert journal.events[-1][0] == "semantic_investigation_revised"
    payload = journal.events[-1][1]
    assert payload["kind_after"] == "UNKNOWN" and payload["refuted"] is True

    brief1 = investigation_seat(u, str(repo), journal=journal, cache=cache)
    assert brief1 != brief0                      # materially revised
    assert "Do NOT reintroduce" in brief1
    assert state.strategy.kind != kind0
    assert "OptimizerPass::Transform" in brief1 or "Transform" in brief1


def test_retry_hook_without_state_is_a_clean_noop(repo):
    from capybase.investigation import investigation_seat_revise
    journal = _Journal()
    out = investigation_seat_revise(
        _unit_with_move(), ["error: whatever"], {}, journal=journal)
    assert out is None and journal.events == []


def test_retry_hook_weakened_case_keeps_ops_and_adds_missing_fact(repo):
    """Unattributed failure: the correspondence weakens (alive), ops
    survive, and the revised brief carries the isolated MISSING_FACT."""
    from capybase.investigation import investigation_seat_revise
    journal = _Journal()
    cache: dict = {}
    u = _unit_with_move()
    brief0 = investigation_seat(u, str(repo), journal=journal, cache=cache)
    rev = investigation_seat_revise(
        u, ["error: expected ';' before '}' token"], cache,
        journal=journal)
    assert rev is not None and not rev.refuted_any
    brief1 = investigation_seat(u, str(repo), journal=journal, cache=cache)
    assert brief1 != brief0
    assert "MISSING_FACT" in brief1 or "UNRESOLVED" in brief1


# --- review fix (S30-211): the revision loop stays live on attempt 2 -----------

def test_second_revision_can_refute_a_weakened_claim(repo):
    """Attempt 1 fails unattributed (the claim WEAKENS into
    unresolveds); attempt 2's failure NAMES the object — the claim must
    now be REFUTED. claims_for_strategy reads unresolveds too, else
    the loop goes deaf after the first revision."""
    from capybase.investigation import investigation_seat_revise
    journal = _Journal()
    cache: dict = {}
    u = _unit_with_move()
    investigation_seat(u, str(repo), journal=journal, cache=cache)
    # attempt 1: unattributed -> weakened, alive
    rev1 = investigation_seat_revise(
        u, ["error: expected ';' before '}' token"], cache, journal=journal)
    assert rev1 is not None and not rev1.refuted_any
    # attempt 2: the failure names the migrated-to symbol
    rev2 = investigation_seat_revise(
        u, ["error: 'OptimizerPass::Transform' undeclared here"], cache,
        journal=journal, step=3)
    assert rev2 is not None and rev2.refuted_any
    assert rev2.successor_reentry, "attempt 2 must re-enter successor search"
    ev = journal.events[-1][1]
    assert ev["refuted"] is True and ev["kind_after"] == "UNKNOWN"


# --- F1a (S30-227): the mid-token split is dead ------------------------------

def test_mid_token_seed_split_is_fixed():
    """'ConstructorSlot' must never split to 'nstructorSlot' — the
    return-type chunk now requires trailing whitespace (the bug that
    squandered trial-1's only decision engagement)."""
    from capybase.investigation import _seed_symbol, _looks_like_definition
    u = _Unit(replayed=_Side("ConstructorSlot(self, x):\n    pass\n"))
    assert _seed_symbol(u) == "ConstructorSlot"
    assert _looks_like_definition(
        "ConstructorSlot(self, x):", "ConstructorSlot")
    assert not _looks_like_definition(
        "ConstructorSlot(self, x):", "nstructorSlot")
    # the qualified/free/def shapes all still extract
    assert _seed_symbol(_Unit(replayed=_Side(
        "void OptimizerPass::Transform(Token &t) {"))) == "Transform"
    assert _seed_symbol(_Unit(replayed=_Side(
        "void Transform(Token &t) {"))) == "Transform"


def test_moved_to_object_never_matches_a_mid_token():
    import pathlib, tempfile
    from capybase.search_expansion import SearchExpander
    d = pathlib.Path(tempfile.mkdtemp()); (d / "src").mkdir()
    (d / "src" / "a.cpp").write_text("void ConstructorSlot(int x) {\n}\n")
    res = SearchExpander(d).expand("moved_to_object", "nstructorSlot")
    assert res.hits == []          # the garbage token matches NOTHING
    res2 = SearchExpander(d).expand("moved_to_object", "ConstructorSlot")
    assert len(res2.hits) == 1     # the whole name matches


def test_rr17_14_comparisons_are_not_assignment_writes():
    """RR17-14: the member-access LHS filter searched the BARE '='
    character — the '=' inside ==/!=/<=/>= read every member before
    a comparison as an LHS WRITE and dropped its seed entirely
    (probe pre-fix: 'if response.status_code == 200:' returned None;
    all four comparison shapes silenced). A REAL assignment '=' is
    the lookaround match (excluding the compound operators); the
    plain write shape stays filtered."""
    from capybase.investigation import classify_line

    cases = [
        "if response.status_code == 200:",
        "if obj.flag != False:",
        "while obj.count <= 10:",
        "assert obj.threshold >= limit",
        "x = obj.field + 1",          # a genuine READ on the RHS
    ]
    for line in cases:
        s = classify_line(line)
        assert s is not None, f"comparison misread as a write: {line!r}"
        assert s.syntactic_role == "member_access"
    # the LHS write keeps declining (the filter's purpose)
    assert classify_line("params.can_be_null = True") is None


def test_rr21_36_rhs_member_reads_survive_lhs_shadowing():
    """RR21-36 (fails pre-fix, both legs): the member-access LHS
    exclusion located names with an index-0 s.find(name) — (1) a
    substring inside an LHS identifier shadowed the RHS read
    ('total_count' contained stats.count's 'count') and (2) a
    same-name LHS write target shadowed the RHS occurrence
    ('cfg.enabled = sanitize(cfg.enabled)': the LHS hit dropped BOTH
    seeds) — every in-place field update and prefixed-variable
    assignment lost its member seed, blinding hypothesis generation
    (probed pre-fix: all three shapes None). A READ is an occurrence
    strictly after the '=' now; only a name with NO RHS occurrence
    is the written member."""
    from capybase.investigation import classify_line
    # leg 1: substring shadowing
    s1 = classify_line("total_count = stats.count")
    assert s1 is not None and s1.spelling == "count"
    assert s1.receiver == "stats"
    # leg 2: same-name in-place update
    s2 = classify_line("cfg.enabled = sanitize(cfg.enabled)")
    assert s2 is not None and s2.spelling == "enabled"
    s3 = classify_line(
        "options.timeout = get_timeout(options.timeout)")
    assert s3 is not None and s3.spelling == "timeout"
    # controls: the LHS write stays excluded; plain reads and the
    # RR17-14 comparison leg unchanged
    assert classify_line("params.can_be_null = True") is None
    s4 = classify_line("x = obj.field")
    assert s4 is not None and s4.spelling == "field"
    s5 = classify_line("if obj.flag == True:")
    assert s5 is not None and s5.spelling == "flag"
    s6 = classify_line("a->ptr = b->other")
    assert s6 is not None and s6.spelling == "other"
