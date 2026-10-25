"""M15-3(c): the decision-guided investigation loop — NONE_MATCH is not
termination. Stubbed transport (offline); the synthetic moved repo from
the expansion pins is reused.

The two M15-3 acceptance shapes at LOOP level:
- initial candidates miss the evolved entity, the decision answers
  NONE, picks the expansion strategy, and the NEW candidates are
  re-screened to a chosen correspondence;
- no decision endpoint at all -> deterministic B-mode (the M15-10
  B-arm shape), candidates surfaced unscreened.
"""

from __future__ import annotations

import pytest

from capybase.config import SystemOneConfig
from capybase.decisions import (
    NONE_OF_THE_ABOVE,
    SystemOneClient,
    TransportError,
)
from capybase.hypothesis import DECISION
from capybase.investigation import (
    B_MODE_STRATEGY_ORDER,
    STOP_INVESTIGATING,
    Correspondence,
    InvestigationLoop,
)
from capybase.search_expansion import SearchExpander
from tests.test_search_expansion import MOVED_REPO


@pytest.fixture()
def repo(tmp_path):
    for rel, text in MOVED_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.lstrip(), encoding="utf-8")
    return tmp_path


class ScriptedTransport:
    """Returns queued answers (choice strings), recording the questions."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.questions: list[dict] = []

    def __call__(self, url, body, headers, timeout):
        import json
        q = json.loads(body.decode("utf-8"))
        self.questions.append(q)
        if not self.answers:
            return {"choice": NONE_OF_THE_ABOVE}
        return {"choice": self.answers.pop(0)}


def _client(transport) -> SystemOneClient:
    return SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1),
        transport=transport)


def _initial_wrong() -> list[Correspondence]:
    # a wrong first candidate (the OLD site itself, as a naive
    # same-file screen would offer)
    return [Correspondence(symbol="Transform", repo_path="src/old/factory.cpp",
                           line=2, line_text="void TransformerFactory::Transform(Token &t) {",
                           chosen_by="deterministic")]


def test_none_match_expands_and_rescreens_to_the_moved_entity(repo):
    """THE acceptance shape: initial candidate wrong -> decision answers
    NONE -> picks moved_to_object -> expansion surfaces the NEW site ->
    re-screen chooses it."""
    initial = _initial_wrong()
    moved_text = "void OptimizerPass::Transform(Token &t) {"

    class Dynamic(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            self.questions.append(q)
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                opts = list(_q1.get("criteria", {}))
                for o in opts:
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": NONE_OF_THE_ABOVE}
            return {"choice": "SCAN_TREE_DEFINITIONS"}

    dyn = Dynamic([])
    loop = InvestigationLoop(_client(dyn), SearchExpander(repo))
    res = loop.investigate("Transform", initial,
                           subject_path="src/old/factory.cpp")
    assert res.decision_guided and res.decisions_ok == 3
    assert len(res.correspondences) == 1
    chosen = res.correspondences[0]
    assert chosen.repo_path == "src/new/passes.cpp"
    assert chosen.chosen_by == DECISION
    assert chosen.strategy == "moved_to_object"
    assert "NONE_MATCH (not termination)" in res.notes[0]
    # the choice became a decision-evidenced MOVED_TO claim in the graph
    h = res.graph.hypotheses[0]
    assert h.status == "CONFIRMED"
    assert h.claims[0].claim.predicate == "MOVED_TO"
    assert h.claims[0].source == DECISION
    assert h.claims[0].claim.subject.repo_path == "src/old/factory.cpp"


def test_direct_match_never_expands(repo):
    t = ScriptedTransport([])
    # dynamic: answer the FIRST screen with the (wrong-but-offered)
    # initial candidate text
    class EchoFirst(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            return {"choice": list(q.get("questions", {}).get(
                "q", {}).get("criteria", {}))[0]}
    loop = InvestigationLoop(_client(EchoFirst([])), SearchExpander(repo))
    res = loop.investigate("Transform", _initial_wrong(),
                           subject_path="src/old/factory.cpp")
    assert res.rounds_used == 1 and res.strategies_tried == []
    assert res.correspondences[0].repo_path == "src/old/factory.cpp"


def test_honest_stop_when_decision_says_stop(repo):
    class Stop(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                return {"choice": NONE_OF_THE_ABOVE}
            return {"choice": STOP_INVESTIGATING}
    loop = InvestigationLoop(_client(Stop([])), SearchExpander(repo))
    res = loop.investigate("Transform", _initial_wrong(),
                           subject_path="src/old/factory.cpp")
    assert res.correspondences == []
    assert res.unresolved_symbols == ["Transform"]
    assert any("honest stop" in n for n in res.notes)


def test_no_endpoint_is_b_mode_the_m15_10_b_arm(repo):
    client = SystemOneClient(SystemOneConfig())  # not ready
    loop = InvestigationLoop(client, SearchExpander(repo))
    res = loop.investigate("Transform", _initial_wrong(),
                           subject_path="src/old/factory.cpp")
    assert not res.decision_guided
    assert res.decisions_ok == 0
    # every surfaced correspondence is deterministic + unscreened
    assert res.correspondences and all(
        c.chosen_by == "deterministic" for c in res.correspondences)
    assert set(B_MODE_STRATEGY_ORDER) <= set(res.strategies_tried)
    # the moved site IS among the surfaced candidates (B-mode finds it;
    # what B lacks is the SELECTION)
    assert any(c.repo_path == "src/new/passes.cpp"
               for c in res.correspondences)
    # B-mode claims are INSUFFICIENT_EVIDENCE (unscreened, honest)
    assert all(h.status == "UNRESOLVED" for h in res.graph.hypotheses)


def test_transport_failure_degrades_to_b_mode(repo):
    class Down:
        def __call__(self, url, body, headers, timeout):
            raise TransportError("connection: refused")
    loop = InvestigationLoop(_client(Down()), SearchExpander(repo))
    res = loop.investigate("Transform", _initial_wrong(),
                           subject_path="src/old/factory.cpp")
    assert not res.decision_guided and res.decisions_failed >= 1
    assert any("B-mode" in n for n in res.notes)


def test_rounds_are_bounded(repo):
    class NeverMatch(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                return {"choice": NONE_OF_THE_ABOVE}
            # cycle strategies forever
            return {"choice": "wrapper"}
    loop = InvestigationLoop(_client(NeverMatch([])), SearchExpander(repo))
    res = loop.investigate("Transform", _initial_wrong(),
                           subject_path="src/old/factory.cpp", max_rounds=2)
    assert res.rounds_used <= 2
    assert res.unresolved_symbols == ["Transform"] or res.correspondences


def test_no_candidates_never_asks_an_empty_options_screen(repo):
    """Empty candidate sets skip the screen (an empty-options question is
    a protocol error that would masquerade as a decision failure and
    wrongly abandon guidance) — only the STRATEGY question is asked."""
    class OnlyStrategy(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _crit = q.get("questions", {}).get("q", {}).get("criteria", {})
            assert _crit, "an empty-options question went on the wire"
            self.questions.append(q)
            return {"choice": STOP_INVESTIGATING}
    transport = OnlyStrategy([])
    loop = InvestigationLoop(_client(transport), SearchExpander(repo))
    res = loop.investigate("NoSuchSymbolAnywhere", [],
                           subject_path="src/old/factory.cpp")
    assert res.unresolved_symbols == ["NoSuchSymbolAnywhere"]
    assert res.correspondences == []
    # guidance was NOT abandoned: the strategy question was a real decision
    assert res.decisions_ok == 1 and res.decisions_failed == 0
    # exactly ONE question went out — the strategy question, never a screen
    assert len(transport.questions) == 1
    assert "retrieval action" in (
        transport.questions[0].get("questions", {}).get("q", {}).get(
            "instructions", ""))


def test_rr_f12_none_rejects_only_the_shown_slice(repo):
    """RR-F-12: the screen shows the first 12 candidates and INSTRUCTS
    'answer NONE if the evolved form is not among them' — but the NONE
    branch rejected ALL N (the unshown tail too, forever: `seen` blocked
    re-surfacing). The tail now advances to the NEXT slice: round 2
    screens candidates 13-14 and picks the true one from there."""
    from capybase.investigation import Correspondence as C
    initial = [C(symbol="Transform", repo_path=f"src/f{i}.cpp", line=i + 1,
                 line_text=f"void F{i}::Transform();",
                 chosen_by="deterministic") for i in range(14)]

    class SliceAware(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            self.questions.append(q)
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                opts = list(_q1.get("criteria", {}))
                if any("src/f12.cpp" in o for o in opts):
                    return {"choice": next(
                        o for o in opts if "src/f12.cpp" in o)}
                return {"choice": NONE_OF_THE_ABOVE}   # slice 1: NONE
            return {"choice": list(
                _q1.get("criteria", {}))[0]}            # any strategy

    t = SliceAware([])
    loop = InvestigationLoop(_client(t), SearchExpander(repo))
    res = loop.investigate("Transform", initial,
                           subject_path="src/old/factory.cpp")
    screens = [q for q in t.questions
               if "evolved form" in
               (q.get("questions", {}).get("q", {})
                .get("instructions", ""))]
    assert len(screens) >= 2, "the unshown tail must get its own screen"
    assert not any("src/f13.cpp" in o for o in screens[0]["questions"]
                   ["q"]["criteria"]), "slice 1 shows only the first 12"
    assert any("src/f12.cpp" in o for o in screens[1]["questions"]
               ["q"]["criteria"]), "slice 2 shows the tail"
    assert len(res.correspondences) == 1
    assert res.correspondences[0].repo_path == "src/f12.cpp"


def test_rr_f12_none_line_anchors_do_not_resurface(repo):
    """RR-F-12: the seen-set test used the RAW anchor line (None when
    unset) while adds stored `line or 1` — a None-line anchor re-surfaced
    every round. Normalized on both sides now: an anchor whose path+1 is
    already seen is filtered."""
    from types import SimpleNamespace as NS
    from capybase.investigation import Correspondence as C

    class StubExpander:
        def expand(self, strategy, symbol):
            hit = NS(anchor=NS(repo_path="src/old/factory.cpp", line=None,
                               symbol="OptimizerPass"),
                     line_text="void OptimizerPass::Transform(Token &t) {")
            return NS(hits=[hit])

    class Once(ScriptedTransport):
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            self.questions.append(q)
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                return {"choice": NONE_OF_THE_ABOVE}
            return {"choice": list(_q1.get("criteria", {}))[0]}

    initial = [C(symbol="Transform", repo_path="src/old/factory.cpp",
                 line=1, line_text="x", chosen_by="deterministic")]
    loop = InvestigationLoop(_client(Once([])), StubExpander())
    res = loop.investigate("Transform", initial,
                           subject_path="src/old/factory.cpp")
    # the None-line anchor on the ALREADY-SEEN (path, 1) is filtered —
    # pre-fix it surfaced as a fresh candidate
    assert any("surfaced 0 new" in n for n in res.notes), res.notes
    assert not any(getattr(c, "strategy", None)
                   for c in res.correspondences)
