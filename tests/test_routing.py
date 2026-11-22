"""Tests for difficulty-aware routing.



The legacy ``classify_difficulty`` now delegates to the first-class
:class:`capybase.classifier.ConflictClassification` (band + reasons); this file
covers the routing CONTRACT — the simple/complex label that drives the
orchestrator's fast path vs full pipeline — plus the orchestrator integration.
Band/reason detail coverage lives in ``test_classifier.py``.

Under the classifier:
- a same-line both-modify conflict is ``medium`` → complex (a real conflict
  needing judgment, not "easy");
- disjoint/one-sided/deterministically-mergeable conflicts are ``trivial`` →
  simple;
- multi-hunk, definition-touching, large, or same-symbol-overlap conflicts are
  ``medium``/``hard`` → complex.
"""

from __future__ import annotations

from capybase.classifier import classify
from capybase.conflict_model import VerificationFailure, VerificationResult
from capybase.conflict_model import ConflictSide, ConflictUnit


import pytest


@pytest.fixture(autouse=True)
def _no_patch_map(monkeypatch):
    # P21's coarse kill switch: the whole patch-map layer (shadow
    # passes + the rescue) is default-ON; THIS suite tests the
    # resolver's own machinery (the layer's designated fall-through),
    # so it runs with the layer off.
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")


def _unit(
    *,
    base: str = "def f():\n    return 1",
    current: str = "    return 2",
    replayed: str = "    return 3",
    sibling_count: int = 0,
) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text="def f():\n<<<<<<<\n    return 2\n=======\n    return 3\n>>>>>>>\n",
        marker_span=(1, 5),
        structural_metadata={"sibling_count": sibling_count},
    )


def _disjoint_unit() -> ConflictUnit:
    """Both sides add a DISTINCT non-overlapping line → trivial (det-mergeable)."""
    base = "a = 1\nb = 2\nc = 3\n"
    current = "a = 1\nx = 9\nb = 2\nc = 3\n"  # add x after a
    replayed = "a = 1\nb = 2\nc = 3\ny = 8\n"  # add y after c
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(1, 1),
        structural_metadata={"sibling_count": 0},
    )


# ---------------------------------------------------------------------------
# Label contract: simple vs complex (drives the orchestrator fast path)
# ---------------------------------------------------------------------------


def test_same_line_both_modify_is_complex():
    """A same-line both-modify conflict is medium → complex (needs judgment)."""
    assert classify(_unit()).difficulty == "complex"
    assert classify(_unit()).band == "medium"


def test_disjoint_insertions_are_simple():
    """Disjoint non-overlapping edits are trivial → simple (deterministically
    mergeable, zero LLM judgment needed).
    LAW-MOVED (RR57-27): the composition rules (disjoint_edits &
    friends) are no longer PROVABLY SAFE — the feasibility probe
    feeding the trivial band now accepts only the side-selection
    rules, so disjoint insertions classify by their shape band
    instead. The resolver still merges them deterministically at
    runtime; only the escalation-exempt routing changed."""
    c = classify(_disjoint_unit())
    assert c.difficulty == "complex"
    assert c.band != "trivial"


def test_one_sided_change_is_simple():
    """One side changed, the other conceded → trivial → simple."""
    base = "def f():\n    return 1\n"
    u = _unit(base=base, current="def f():\n    return 2\n", replayed=base)
    c = classify(u)
    assert c.difficulty == "simple"
    assert c.band == "trivial"


def test_classification_carries_reasons():
    """Every classification carries human-readable reasons for the band
    (RR48-19: the reason's CONTENT, not mere presence — the default
    unit is a both-sides-changed conflict and its audit trail must say
    so)."""
    c = classify(_unit())
    assert c.reasons, "expected non-empty reasons for a medium conflict"
    assert all(isinstance(r, str) and r for r in c.reasons), c.reasons
    assert any("both sides changed" in r for r in c.reasons), c.reasons


# ---------------------------------------------------------------------------
# Orchestrator integration: fast path vs full pipeline
# ---------------------------------------------------------------------------


def test_orchestrator_disjoint_unit_uses_fast_path(repo):
    """A deterministically-mergeable conflict routes to the fast path: the
    structural resolver merges it with ZERO LLM calls (the trivial band)."""
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    class CountingClient:
        def __init__(self, payload):
            self.calls = 0
            self._payload = payload

        def complete(self, messages, **kw):
            self.calls += 1
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text=self._payload)

    payload = json.dumps({"resolved_text": "x = 9", "explanation": "m"})
    client = CountingClient(payload)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.model.samples = 3  # would cost 3 if the path weren't trivial
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # Build a real disjoint conflict in the repo so capybase rebases into it.
    from tests.conftest import git
    (repo / "app.py").write_text("a = 1\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 2\nc = 3\ny = 8\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat: add y")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 1\nx = 9\nb = 2\nc = 3\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main: add x")
    git(repo, "checkout", "-q", "feat")

    result = orch.rebase("main")
    assert not result.escalated, result.reason
    # Trivial/deterministically-mergeable → the structural resolver handled it
    # with ZERO LLM calls (the cheap path won).
    assert client.calls == 0, (
        f"disjoint conflict made {client.calls} LLM calls, expected 0 "
        f"(should be deterministically merged)"
    )


def _cascade_off_cfg():
    """RR49-02: the pre-LLM cascade layers OFF so the unit crosses the
    LLM-core classification seat (the sole difficulty_classified emit,
    `if self.config.routing.enabled:` in _resolve_unit_core_inner —
    RR50-06: the old ":23594" line ref drifted within a day; the
    symbol-shape reference does not) — the RR48-19 repair spied a
    run whose unit resolved via routing_dispatch → source_portfolio
    BEFORE that seat, so neither the bomb nor the emit-absence could
    fire on any reachable path (the coverage note conceded it)."""
    from capybase.config import Config
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # the samples_complex test's own recipe (its :351 block — RR51-09:
    # the old :276-283 ref pointed at the Orchestrator/spy setup; the
    # recipe it names lives here): kill the deterministic pre-LLM
    # layers so the conflict reaches the LLM path where the
    # classification seat lives
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    cfg.validation.require_whole_file_validation = False
    cfg.validation.reject_if_drops_a_side = False
    cfg.validation.reject_if_drops_referenced_symbol = False
    cfg.validation.enable_per_unit_syntax_check = False
    return cfg


def test_orchestrator_routing_disabled_unchanged(conflicted_repo, monkeypatch):
    """When routing.enabled is False, behavior is unchanged (no classify call,
    no difficulty_classified journal event) — driven with the cascade layers
    OFF so the classification seat is actually CROSSED (RR49-02: the RR48-19
    repair spied a cascade-resolved run where neither leg could fire; the
    reachable advisory wrapper at _classification_band swallows the bomb, so
    the LLM-core seat — whose lazy import is unguarded — is the one that
    arms)."""
    import json

    from capybase.orchestrator import Orchestrator
    from tests.test_orchestrator import CyclingClient
    from capybase.resolution_engine import ResolutionEngine

    def _bomb(*a, **k):
        raise AssertionError("classify ran with routing disabled")
    import capybase.classifier as _clf
    monkeypatch.setattr(_clf, "classify", _bomb)

    repo = conflicted_repo["repo"]
    payload = json.dumps(
        {"resolved_text": "    return 'hi' + 'howdy'", "explanation": "m"}
    )
    cfg = _cascade_off_cfg()
    # routing.enabled stays False (default).
    engine = ResolutionEngine(cfg.model, client=CyclingClient([payload]))
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    emitted = []
    _orig_emit = orch.journal.emit

    def _spy(evt, payload=None, **kw):
        emitted.append(evt)
        return _orig_emit(evt, payload, **kw)

    orch.journal.emit = _spy
    result = orch.run()
    assert not result.escalated, result.reason
    # the seat was CROSSED (the run resolved through the LLM core —
    # witness: a candidate generation event; RR50-04: this assert also
    # carries the spy's liveness — a second bare non-emptiness assert
    # here was fully subsumed and deleted)
    assert any("candidate" in e for e in emitted), \
        "the cascade-off arm never reached the LLM core"
    assert "difficulty_classified" not in emitted, \
        [e for e in emitted if "difficult" in e]


def test_orchestrator_routing_enabled_emits_difficulty_classified(
        conflicted_repo):
    """RR49-02's twin: with routing.enabled the classify seat DOES fire and
    the difficulty_classified event rides (the emit was unwitnessed
    suite-wide — deleting orchestrator's emit line kept every test green).
    Same cascade-off shape as the disabled twin, so the two differ in
    exactly the flag under test."""
    import json

    from capybase.orchestrator import Orchestrator
    from tests.test_orchestrator import CyclingClient
    from capybase.resolution_engine import ResolutionEngine

    repo = conflicted_repo["repo"]
    payload = json.dumps(
        {"resolved_text": "    return 'hi' + 'howdy'", "explanation": "m"}
    )
    cfg = _cascade_off_cfg()
    cfg.routing.enabled = True
    engine = ResolutionEngine(cfg.model, client=CyclingClient([payload]))
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    events = []
    _orig_emit = orch.journal.emit

    def _spy(evt, payload=None, **kw):
        events.append((evt, payload or {}))
        return _orig_emit(evt, payload, **kw)

    orch.journal.emit = _spy
    result = orch.run()
    assert not result.escalated, result.reason
    classified = [p for e, p in events
                  if e == "difficulty_classified"]
    assert classified, "routing ON never emitted difficulty_classified"
    # the payload carries the classifier's full audit shape (this
    # fixture's unit: both sides changed the same line inside a
    # function definition → hard band, complex difficulty)
    c = classified[0]
    assert c["difficulty"] == "complex" and c["band"] == "hard", c
    assert any("both sides changed" in r for r in c["reasons"]), c


# ---------------------------------------------------------------------------
# Difficulty-aware sample allocation (UAB-lite): samples_complex
# makes complex units draw more samples than the base count.
# ---------------------------------------------------------------------------







def test_risk_engine_honors_samples_ceiling_kwarg():
    """Unit pin for the wiring: RiskEngine.decide's
    samples_ceiling_retries raises the change-type-scaled budget — the
    mechanism the orchestrator uses to make the samples ceiling reachable
    on the standard run() path."""
    from capybase.risk import RiskEngine

    engine = RiskEngine(max_retries_per_unit=1)
    result = VerificationResult(
        candidate_id="c", unit_id="u", passed=False,
        hard_failures=[VerificationFailure(
            validator="syntax", severity="error", message="broken")],
        warnings=[], features={})

    # Without the ceiling: budget = max(1, scaled(1)) -> retry_count 1
    # escalates.
    decision = engine.decide(
        result, retry_count=1, failure_kind="syntax")
    assert decision.action == "escalate"
    # With the ceiling: samples_complex=4 -> 3 retries allowed -> retry.
    decision = engine.decide(
        result, retry_count=1, failure_kind="syntax",
        samples_ceiling_retries=3)
    assert decision.action == "retry", decision
    decision = engine.decide(
        result, retry_count=3, failure_kind="syntax",
        samples_ceiling_retries=3)
    assert decision.action == "escalate"  # ceiling itself is finite




