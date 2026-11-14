"""M15-4: hypothesis-DISCRIMINATING evidence acquisition + the
combined-migration fixture owed to M15-3. All offline (stub transports,
synthetic mini-repos).

THE ABSENCE LAW pins here too: an observation that finds nothing
corroborates nothing and refutes nothing — only positive evidence
upgrades a claim.
"""

from __future__ import annotations

import pytest

from capybase.config import SystemOneConfig
from capybase.decisions import SystemOneClient
from capybase.hypothesis import (
    DETERMINISTIC,
    STATUS_CONFIRMED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ClaimVerdict,
    HypothesisGraph,
    claim_from_strings,
)
from capybase.investigation import (
    Correspondence,
    InvestigationLoop,
)
from capybase.observation import (
    OBS_FIND_MIGRATED_CALLERS,
    OBSERVATIONS,
    Observer,
    observations_bearing_on,
    corroborate,
)
from capybase.search_expansion import SearchExpander


@pytest.fixture()
def two_strategy_repo(tmp_path):
    """The M15-4 acceptance repo: did `bar` migrate DIRECTLY to Baz, or
    through a Wrapper? Real callers already use the Baz form."""
    files = {
        "src/old/a.cpp": "void Foo::bar(int x) {\n  old(x);\n}\n",
        "src/new/baz.cpp": "void Baz::bar(int x) {\n  evolved(x);\n}\n",
        "src/new/wrap.cpp": "void Wrapper::bar(int x) {\n  bar(x);\n}\n",
        "src/migrated.cpp": "void go(int x) {\n  Baz::bar(x);\n}\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def _cv(obj_symbol: str, obj_path: str) -> ClaimVerdict:
    return ClaimVerdict(
        claim=claim_from_strings("src/old/a.cpp", "Foo::bar", "MOVED_TO",
                                 obj_path, obj_symbol),
        verdict=VERDICT_INSUFFICIENT_EVIDENCE,
        evidence={})


def _competing_graph() -> HypothesisGraph:
    g = HypothesisGraph()
    g.split_competing([
        _cv("Baz::bar", "src/new/baz.cpp"),
        _cv("Wrapper::bar", "src/new/wrap.cpp"),
    ])
    return g


# --- unresolved differences + targeting ------------------------------------

def test_unresolved_differences_name_the_competing_objects():
    diffs = _competing_graph().unresolved_differences()
    assert len(diffs) == 1
    d = diffs[0]
    assert d["kind"] == "competing_objects"
    assert d["subject"] == "src/old/a.cpp:Foo::bar"
    # MOVED-LAW PIN (RR34-21): the candidates are FILE-QUALIFIED
    # (split_competing's own obj_key law, carried up to the ledger —
    # the bare symbol collapsed two files' same-named objects and
    # the discriminating-evidence acquisition was never told).
    assert dict(d["candidates"]) == {
        "src/new/baz.cpp:Baz::bar": "src/new/baz.cpp",
        "src/new/wrap.cpp:Wrapper::bar": "src/new/wrap.cpp"}


def test_observations_target_only_live_differences():
    # competing_objects differences bear on 3 of the 4 probes
    bearing = observations_bearing_on(
        _competing_graph().unresolved_differences())
    assert OBS_FIND_MIGRATED_CALLERS in bearing
    assert len(bearing) == 3
    # a resolved graph (no differences) runs NOTHING
    assert observations_bearing_on([]) == []


def test_observation_vocabulary_is_bounded():
    assert len(OBSERVATIONS) == 4
    with pytest.raises(ValueError, match="bounded vocabulary"):
        Observer(SearchExpander(".")).observe("read_the_docs",
                                              symbol="x")


# --- THE ABSENCE LAW ---------------------------------------------------------

def test_positive_evidence_upgrades_only_the_matching_hypothesis(
        two_strategy_repo):
    """THE M15-4 acceptance shape: callers of the Baz form exist — the
    direct-migration hypothesis upgrades, the wrapper hypothesis is NOT
    refuted by the absence of Wrapper callers (absence != falsity), and
    the eventual brief (graph.best) CHANGES."""
    graph = _competing_graph()
    before_statuses = {h.label: h.status for h in graph.hypotheses}
    assert before_statuses["competing:Foo::bar:src/new/baz.cpp:Baz::bar"] == "UNRESOLVED"
    observer = Observer(SearchExpander(two_strategy_repo))
    outcome = observer.observe(
        OBS_FIND_MIGRATED_CALLERS, symbol="Foo::bar",
        evolved_symbol="Baz::bar", evolved_path="src/new/baz.cpp")
    assert outcome.found_any
    assert outcome.found[0]["repo_path"] == "src/migrated.cpp"
    notes = corroborate(outcome, graph)
    by_label = {h.label: h for h in graph.hypotheses}
    direct = by_label["competing:Foo::bar:src/new/baz.cpp:Baz::bar"]
    wrapper = by_label["competing:Foo::bar:src/new/wrap.cpp:Wrapper::bar"]
    # the direct hypothesis upgraded with the observation as evidence
    assert direct.status == STATUS_CONFIRMED
    assert direct.claims[0].source == f"{DETERMINISTIC}:{OBS_FIND_MIGRATED_CALLERS}"
    assert direct.claims[0].evidence[OBS_FIND_MIGRATED_CALLERS]
    # the wrapper hypothesis is NOT refuted — still unresolved, untouched
    assert wrapper.claims[0].verdict == VERDICT_INSUFFICIENT_EVIDENCE
    assert wrapper.status == "UNRESOLVED"
    # and the eventual brief changed: the direct hypothesis was
    # UNINFORMED (UNRESOLVED) before the observation and is CONFIRMED
    # after — the strategy-changing difference it bought
    after = graph.best()
    assert after is direct and after.status == STATUS_CONFIRMED


def test_absence_corroborates_nothing(tmp_path):
    graph = _competing_graph()
    empty = tmp_path
    (empty / "src").mkdir()
    observer = Observer(SearchExpander(empty))
    outcome = observer.observe(
        OBS_FIND_MIGRATED_CALLERS, symbol="Foo::bar",
        evolved_symbol="Baz::bar", evolved_path="src/new/baz.cpp")
    assert not outcome.found_any
    notes = corroborate(outcome, graph)
    assert any("absence is never proof" in n for n in notes)
    assert all(h.status == "UNRESOLVED" for h in graph.hypotheses)


# --- decision-guided acquisition ----------------------------------------------

class RecordingTransport:
    def __init__(self, answer: str):
        self.answer = answer
        self.questions: list[dict] = []

    def __call__(self, url, body, headers, timeout):
        import json
        q = json.loads(body.decode("utf-8"))
        self.questions.append(q)
        return {"choice": self.answer}


def _client(transport) -> SystemOneClient:
    return SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1), transport=transport)


def test_decision_picks_the_observation_fail_open_deterministic(
        two_strategy_repo):
    t = RecordingTransport("find_migrated_callers")
    graph = _competing_graph()
    outcome, notes = _acquire(two_strategy_repo, graph, t)
    assert outcome.observation == OBS_FIND_MIGRATED_CALLERS
    assert t.questions and "discriminate" in (
        t.questions[0].get("questions", {}).get("q", {}).get(
            "instructions", ""))
    # fail-open: no client at all -> deterministic first-bearing choice
    graph2 = _competing_graph()
    outcome2, _ = _acquire(two_strategy_repo, graph2, None)
    assert outcome2.observation == "find_migrated_callers"


def _acquire(repo, graph, transport):
    from capybase.observation import acquire_discriminating
    client = _client(transport) if transport is not None else None
    return acquire_discriminating(
        Observer(SearchExpander(repo)), graph, symbol="Foo::bar",
        evolved_symbol="Baz::bar", evolved_path="src/new/baz.cpp",
        client=client)


# --- the combined-migration fixture (owed to M15-3) ----------------------------

COMBINED_REPO = {
    "src/old/factory.cpp":
        "void TransformerFactory::Transform(Token &t) {\n  old(t);\n}\n",
    "src/new/passes.cpp":
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n",
    "src/caller/user.cpp":
        "void run(TransformerFactory &f, Token &t) {\n  f.Transform(t);\n}\n",
}


@pytest.fixture()
def combined_repo(tmp_path):
    for rel, text in COMBINED_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def test_combined_migration_two_interacting_transformations(combined_repo):
    """THE M15-3 acceptance shape: ONE investigation identifies the move
    AND the added argument, composed into ONE multi-claim hypothesis."""
    moved_text = "void OptimizerPass::Transform(Token &t, int depth) {"

    class PickMoved:
        def __init__(self):
            self.questions = []

        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            self.questions.append(q)
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                for o in _q1.get("criteria", {}):
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "moved_to_object"}

    loop = InvestigationLoop(_client(PickMoved()),
                             SearchExpander(combined_repo))
    res = loop.investigate("Transform", [],
                           subject_path="src/old/factory.cpp")
    assert len(res.correspondences) == 1
    assert res.correspondences[0].repo_path == "src/new/passes.cpp"
    # ONE hypothesis carrying BOTH interacting transformations
    assert len(res.graph.hypotheses) == 1
    h = res.graph.hypotheses[0]
    preds = [c.claim.predicate for c in h.claims]
    assert preds == ["MOVED_TO", "ARGUMENT_ADDED"]
    assert h.status == STATUS_CONFIRMED
    arity = h.claims[1]
    assert arity.evidence["definition_arity"] == 2
    assert arity.evidence["old_call_arities"] == [1]
    assert arity.source == "deterministic:check_signature_arity"


def test_unchanged_arity_adds_no_claim(tmp_path):
    """An arity that did not change composes nothing — claims are only
    made for transformations that happened."""
    (tmp_path / "a.cpp").write_text(
        "void Foo::Transform(Token &t) {\n  old(t);\n}\n", encoding="utf-8")
    (tmp_path / "b.cpp").write_text(
        "void Baz::Transform(Token &t) {\n  evolved(t);\n}\n",
        encoding="utf-8")
    (tmp_path / "c.cpp").write_text(
        "void run(Foo &f, Token &t) {\n  f.Transform(t);\n}\n",
        encoding="utf-8")
    class PickBaz:
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                for o in _q1.get("criteria", {}):
                    if "b.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "moved_to_object"}
    loop = InvestigationLoop(_client(PickBaz()), SearchExpander(tmp_path))
    res = loop.investigate("Transform", [], subject_path="a.cpp")
    assert [c.claim.predicate for c in res.graph.hypotheses[0].claims] == [
        "MOVED_TO"]
    assert res.graph.hypotheses[0].status == STATUS_CONFIRMED


# --- review fix (S30-205): positive existence evidence vs DELETED ---------------

def test_positive_evidence_contradicts_deleted_never_upgrades_it(tmp_path):
    """Callers of a symbol FOUND = the symbol exists: a DELETED claim on
    it is CONTRADICTED (positive counter-evidence), never upgraded to
    SUPPORTED — the upgrade path is migration-direction claims only."""
    from capybase.hypothesis import VERDICT_CONTRADICTED
    g = HypothesisGraph()
    g.split_competing([
        ClaimVerdict(claim=claim_from_strings(
            "src/old/a.cpp", "Foo::bar", "DELETED",
            "src/old/a.cpp", "Foo::bar"),
            verdict=VERDICT_INSUFFICIENT_EVIDENCE),
        ClaimVerdict(claim=claim_from_strings(
            "src/old/a.cpp", "Foo::bar", "MOVED_TO",
            "src/new/baz.cpp", "Foo::bar"),
            verdict=VERDICT_INSUFFICIENT_EVIDENCE),
    ])
    (tmp_path / "src").mkdir()
    (tmp_path / "src/live.cpp").write_text(
        "void go(int x) {\n  Foo::bar(x);\n}\n", encoding="utf-8")
    outcome = Observer(SearchExpander(tmp_path)).observe(
        OBS_FIND_MIGRATED_CALLERS, symbol="Foo::bar",
        evolved_path="src/new/baz.cpp")
    assert outcome.found_any
    notes = corroborate(outcome, g)
    assert any("contradicted 1" in n for n in notes)
    by_pred = {h.claims[0].claim.predicate: h for h in g.hypotheses}
    assert by_pred["DELETED"].status == "REFUTED"
    assert by_pred["MOVED_TO"].status == STATUS_CONFIRMED


def test_rr18_05_param_count_is_top_level_only():
    """RR18-05 (fails pre-fix): _param_count counted EVERY comma in
    the group — nested calls, tuple literals, and defaulted tuples
    each added phantom parameters, so a surviving old call
    foo(bar(1, 2)) read arity 2 and 'matched' a def foo(a, b),
    masking exactly the arity drift the probe exists to detect.
    Top-level commas only (brackets nest; '<' deliberately stays
    out — a comparison arg would drop its own separators); a
    python trailing comma is not a separator."""
    from capybase.observation import _param_count
    assert _param_count("foo(bar(1, 2))") == 1      # pre: 2
    assert _param_count("foo(a, (1, 2), c)") == 3   # pre: 4
    assert _param_count("foo(x=(1, 2))") == 1       # pre: 2
    assert _param_count("foo(a,)") == 1             # trailing comma
    assert _param_count("foo(a, b)") == 2
    assert _param_count("foo()") == 0


def test_rr24_77_deleted_vs_migrated_is_discriminable():
    """RR24-77 (fails pre-fix on both legs): BEARS_ON routed
    deleted_vs_migrated ONLY to the count observation (which
    corroborate cannot act on — the pair was permanently
    undiscriminable), and corroborate's obj-symbol filter could
    never reach the DELETED claim (its obj is the OLD name; the
    outcome names the NEW one) despite its own hand-written
    DELETED-contradiction branch. Positive migration evidence now
    discriminates: the migration upgrades, the deletion
    contradicts on the supported SUBJECT."""
    from capybase.decisions import ComponentClaim, SourceAnchor
    from capybase.hypothesis import (HypothesisGraph,
                                     VERDICT_CONTRADICTED,
                                     VERDICT_INSUFFICIENT_EVIDENCE,
                                     VERDICT_SUPPORTED)
    from capybase.observation import (OBS_FIND_MIGRATED_CALLERS,
                                      ObservationOutcome, corroborate,
                                      observations_bearing_on)

    mov = ClaimVerdict(ComponentClaim(
        SourceAnchor("a.py", "old_fn", 1), "MOVED_TO",
        SourceAnchor("b.py", "new_fn", 1)),
        VERDICT_INSUFFICIENT_EVIDENCE)
    dele = ClaimVerdict(ComponentClaim(
        SourceAnchor("a.py", "old_fn", 1), "DELETED",
        SourceAnchor("a.py", "old_fn", 1)),
        VERDICT_INSUFFICIENT_EVIDENCE)
    g = HypothesisGraph()
    g.split_competing([mov, dele])

    # leg 1: the difference now bears a POSITIVE observation
    assert OBS_FIND_MIGRATED_CALLERS in observations_bearing_on(
        g.unresolved_differences())

    # leg 2: positive evidence at the NEW name upgrades the
    # migration AND contradicts the deletion
    out = ObservationOutcome(
        observation=OBS_FIND_MIGRATED_CALLERS, symbol="new_fn",
        found=[{"repo_path": "b.py", "line": 3,
                "line_text": "new_fn()"}])
    notes = corroborate(out, g)
    assert any("upgraded 1, contradicted 1" in n for n in notes)
    verdicts = {c.claim.predicate: c.verdict
                for h in g.hypotheses for c in h.claims}
    assert verdicts["MOVED_TO"] == VERDICT_SUPPORTED
    assert verdicts["DELETED"] == VERDICT_CONTRADICTED


def test_rr53_09_param_count_counts_the_symbols_own_group():
    """RR53-09: _param_count counted the FIRST parenthesized group on
    the line — for predicate-style call heads that is the ENCLOSING
    group (`if (compute(x, y) > 0) {` → 1 while the true arity is 2;
    `while (isOpen()) {` → 1 vs 0), and _arity_claims minted FALSE
    deterministic ARGUMENT_ADDED verdicts from it while genuinely
    drifted call sites were MASKED (max(old) defeated both branches).
    The walk is anchored to the symbol's own group now; the def side
    (unanchored) is correct as-is."""
    from capybase.observation import _param_count, _symbol_group_anchor
    for line, sym, want in [
        ("if (compute(x, y) > 0) {", "compute", 2),
        ("while (isOpen()) {", "isOpen", 0),
        ("assert(compute(a, b));", "compute", 2),
        ("int compute(int a, int b) {", "compute", 2),
        ("result = wrap(compute(x), 3);", "compute", 1),
    ]:
        got = _param_count(line, _symbol_group_anchor(line, sym))
        assert got == want, (line, got, want)
    # the def side stays unanchored-correct (the group IS the params)
    assert _param_count("int compute(int a, int b) {") == 2


def test_rr53_12_migrated_callers_site_level_and_same_name_skip():
    """RR53-12's two legs: (1) the migrated-callers probe excludes the
    DEFINITION SITE, not the whole evolved file — same-file callers of
    the evolved name are legitimate migration evidence the old
    file-level filter dropped; (2) for a SAME-NAME move
    (evolved == symbol) the probe would run the identical expand as
    count_old_sites_remaining under the opposite label — its hits are
    pre-existing callers, and the investigation layer SKIPS it (the
    remaining-sites probe reports the same sites honestly)."""
    from types import SimpleNamespace as NS
    from capybase.observation import Observer

    class FakeExpander:
        def expand(self, kind, target):
            assert kind == "original_callers" and target == "new_name"
            return NS(hits=[
                NS(anchor=NS(repo_path="a.cpp", line=10),
                   line_text="call(new_name);"),      # the def site itself
                NS(anchor=NS(repo_path="a.cpp", line=42),
                   line_text="other(new_name);"),     # SAME-FILE caller
                NS(anchor=NS(repo_path="b.cpp", line=5),
                   line_text="use(new_name);"),       # other-file caller
            ])

    obs = Observer(FakeExpander())
    out = obs.observe("find_migrated_callers", symbol="old_name",
                      evolved_symbol="new_name",
                      evolved_path="a.cpp", evolved_line=10)
    locs = [(f["repo_path"], f["line"]) for f in out.found]
    # the def site excluded; the SAME-FILE caller and the other-file
    # caller both ride (the old file-level filter dropped a.cpp:42)
    assert locs == [("a.cpp", 42), ("b.cpp", 5)], locs


def test_rr55_06_arity_evidence_carries_counted_group_provenance():
    """RR55-06 (RR53-09's unlanded blueprint leg): the counted-group
    PROVENANCE rides the evidence — which site, at which group offset,
    produced each arity. On a predicate-style head the offset is
    NONZERO (the symbol's own group sits inside the enclosing one),
    so a reader can verify the anchored count without re-deriving the
    scan."""
    from types import SimpleNamespace as NS
    from capybase.observation import Observer

    class FakeExpander:
        def expand(self, kind, target):
            if kind == "moved_to_object":
                return NS(hits=[NS(anchor=NS(repo_path="d.cpp", line=3),
                                   line_text="int compute(int a, int b) {")])
            assert kind == "original_callers" and target == "old_compute"
            return NS(hits=[
                NS(anchor=NS(repo_path="a.cpp", line=7),
                   line_text="if (old_compute(x, y) > 0) {"),
                NS(anchor=NS(repo_path="b.cpp", line=9),
                   line_text="r = old_compute(z);"),
            ])

    out = Observer(FakeExpander()).observe(
        "check_signature_arity", symbol="old_compute",
        evolved_symbol="new_compute", evolved_path="d.cpp")
    prov = out.evidence["counted_group_provenance"]
    assert [(p["repo_path"], p["line"]) for p in prov] == [
        ("a.cpp", 7), ("b.cpp", 9)], prov
    # the predicate-style head's group offset is INSIDE the enclosing
    # group (nonzero); the plain call's is at the symbol itself
    assert prov[0]["group_offset"] > 0, prov
    assert prov[1]["group_offset"] > 0, prov
    assert out.evidence["old_call_arities"] == [1, 2]


def test_rr55_06_dispatch_reads_parameters_only():
    """RR55-06: observe()'s evolved_line dispatch read co_varnames —
    which also carries LOCALS. A probe with a local named evolved_line
    (never a parameter) would have matched and the call then raised
    TypeError on the unexpected kwarg. The dispatch reads
    co_varnames[:argcount] (parameters only) now — the hostile probe
    routes through the no-evolved_line branch and runs clean."""
    from types import SimpleNamespace as NS
    from capybase.observation import Observer

    class ObserverWithLocalProbe(Observer):
        def _observe_count_old_sites_remaining(
                self, *, symbol, evolved_symbol, evolved_path):
            evolved_line = None  # a LOCAL, not a parameter
            return NS(found=[], evidence={"local": evolved_line})

    out = ObserverWithLocalProbe(NS()).observe(
        "count_old_sites_remaining", symbol="x",
        evolved_symbol="y", evolved_path="p", evolved_line=3)
    assert out is not None
