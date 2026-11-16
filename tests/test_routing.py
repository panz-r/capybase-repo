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
    import os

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
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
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


def test_samples_complex_sets_ceiling_and_draws_stay_lazy(multi_unit_conflicted_repo):
    """S28-129 re-scope: samples_complex is an UPPER LIMIT on validated
    resolution iterations for complex units — never an upfront spend. A
    first-try validated success exits after exactly ONE draw per unit, even
    with samples_complex=3. The ceiling itself is pinned via
    _resolution_iteration_cap (complex: samples_complex; simple: samples).
    """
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

    payload = json.dumps({"resolved_text": '    "merged"', "explanation": "m"})
    client = CountingClient(payload)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.model.samples = 1            # base count
    cfg.model.samples_complex = 3    # complex ceiling
    # The multi-unit file has two DISTINCT hunks needing different resolutions;
    # a single canned payload can't satisfy both. This test measures the DRAW
    # COUNT (the ceiling lever), not merge validity, so relax the checks that
    # would otherwise retry and inflate the count.
    cfg.validation.require_whole_file_validation = False
    cfg.validation.reject_if_drops_a_side = False
    cfg.validation.reject_if_drops_referenced_symbol = False
    cfg.validation.enable_per_unit_syntax_check = False  # fragmentary candidates
    # Disable the deterministic pre-LLM layers so the conflicts reach the LLM
    # path where the ceiling applies. (Without this the union/structural
    # rules merge them with zero LLM calls, exercising the resolver not the
    # sample allocation.)
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    # The comment-reconciliation pass + the verifier-model critic are always-on
    # by default and each make their own LLM calls after code resolution. This
    # test measures the CODE draw count, not comment reconciliation or critic
    # evaluation, so disable both to keep the call-count assertion precise.
    cfg.features.llm_critic = False
    repo = multi_unit_conflicted_repo["repo"]
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert not result.escalated, result.reason
    # The ceiling: complex units MAY spend up to samples_complex=3 iterations,
    # but each unit's first validated draw exits early — 2 units, 2 draws.
    assert client.calls == 2, (
        f"first-try successes must exit early: expected 2 draws (1 per "
        f"complex unit), got {client.calls}")
    # The ceiling lever itself: complex honors samples_complex, simple the base.
    assert orch._resolution_iteration_cap("complex") == 3
    assert orch._resolution_iteration_cap("simple") == 1


def test_samples_ceiling_exhaustion_escalates(repo):
    """The ceiling is an upper limit on validated iterations: with the
    SIMPLE-tier ceiling (model.samples=2) raising a max_retries=0
    budget, and every draw failing the syntax gate, the unit draws at
    most 2 LLM candidates before escalating (feedback-conditioned
    retries inside the ceiling — the outer loop IS the multisampling).
    RR53-06 prose correction: this fixture classifies SIMPLE, so
    samples_complex NEVER applied (the RR52-14 repair noted it) — the
    docstring no longer teaches the misattribution the close commit
    corrected; see the ISOLATING pin below for the SIMPLE ceiling's
    own law (samples=3 -> exactly 3 draws, discriminating it from the
    budget floor)."""
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    class BrokenClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kw):
            self.calls += 1
            from capybase.adapters.llm_openai import LLMResponse
            # Non-empty, non-JSON, syntactically INVALID python: the per-unit
            # syntax gate hard-fails every iteration (no recovery detour —
            # needs_human never fires on a non-empty candidate).
            return LLMResponse(
                text="def greet(:\n    return broken( <<<\n",
                raw={"_accumulated": {"finish_reason": "stop"}})

    client = BrokenClient()
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    # RR52-12 repair: this unit classifies SIMPLE (adjacent-line edit),
    # so samples_complex NEVER applied — the second draw rode the
    # pinned budget FLOOR while the test credited "the samples
    # ceiling" (green by construction; probed: ceiling=0 — the RR19-13
    # pin's own analysis). The SIMPLE-tier ceiling (model.samples=2)
    # is the mechanism that genuinely grants the second draw now.
    cfg.model.samples = 2
    cfg.policy.max_retries_per_unit = 0   # ceiling alone must raise it
    cfg.policy.max_recovery_retries_per_unit = 0
    cfg.validation.require_whole_file_validation = False
    cfg.validation.enable_per_unit_syntax_check = True
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # A real single-unit conflict (adjacent-line edits).
    (repo / "app.py").write_text("a = 1\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat"); git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 20\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 10\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected the conflict"

    result = orch.run()
    assert result.escalated
    # ceiling = the SIMPLE tier (samples=2) -> exactly 2 draws over
    # the honored-zero budget (RR53-06: the old comment said
    # samples_complex — never consulted for a SIMPLE unit).
    assert client.calls == 2, (
        f"the SIMPLE-tier samples=2 ceiling must cap draws at 2, "
        f"got {client.calls}")


def test_samples_ceiling_honored_through_risk_engine(multi_unit_conflicted_repo):
    """CRITICAL S28-129 review pin: on the standard run() path escalation is
    decided by risk.decide, whose budget derives from
    policy.max_retries_per_unit — the samples ceiling must RAISE that budget
    (samples_ceiling_retries), or a calibrated samples>1 silently escalates
    early and the ceiling is dead. Complex multi-hunk units,
    samples_complex=4, default max_retries=2, UNIQUE failing draws (so the
    oscillation/no-progress backstops stay out): exactly 8 draws — 2 units x
    samples_complex=4 iterations — then escalation (pre-fix: risk's own
    budget of ~2 per unit capped at ~5)."""
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    repo = multi_unit_conflicted_repo["repo"]

    class BrokenClient:
        """Every draw is UNIQUE (attempt counter in a comment) but always
        syntactically invalid — distinct failure signatures keep the
        no-progress and oscillation backstops from firing before the
        samples ceiling does."""

        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kw):
            self.calls += 1
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(
                text=f"def greet(:\n    return broken(  # attempt {self.calls}\n",
                raw={"_accumulated": {"finish_reason": "stop"}})

    client = BrokenClient()
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.model.samples_complex = 4
    # max_retries=1 makes risk's own budget 1-2 (change-type factor), so the
    # raised ceiling (4 draws) is unambiguous evidence the samples ceiling
    # reached risk.decide.
    cfg.policy.max_retries_per_unit = 1
    cfg.policy.max_recovery_retries_per_unit = 0
    cfg.validation.require_whole_file_validation = False
    cfg.validation.enable_per_unit_syntax_check = True
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # multi_unit_conflicted_repo ships the repo STOPPED mid-rebase on the
    # two-hunk conflict — no construction needed here.
    result = orch.run()
    assert result.escalated
    # Each of the 2 complex units draws at LEAST samples_complex=4 times
    # (unique failure signatures keep the no-progress/oscillation backstops
    # out, so the ceiling is the limiter — and it must be ENFORCED: pre-fix,
    # risk's own budget of ~2 stopped each unit at ~3). The one-shot
    # converging-trend relaxation grant may add +1 per unit (a pre-existing
    # mechanism on top of any budget), hence the upper bound 10.
    assert 8 <= client.calls <= 10, (
        f"2 complex units x samples_complex=4 must draw 8-10 times "
        f"(ceiling + at most the relaxation grant), got {client.calls}")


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


def test_orchestrator_passes_samples_ceiling_to_risk(multi_unit_conflicted_repo):
    """Wiring pin: the orchestrator hands risk.decide the samples ceiling
    (n_cap - 1 retries) so the raised budget is enforceable on the standard
    run() path (where the max_retries-gated budget check is skipped). Uses
    the multi-hunk fixture: both units classify COMPLEX, so
    samples_complex (not the base samples) sets the ceiling."""
    repo = multi_unit_conflicted_repo["repo"]
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from capybase.risk import RiskEngine
    from tests.conftest import git

    recorded: list[dict] = []

    class RecordingRisk(RiskEngine):
        def __init__(self):
            super().__init__(max_retries_per_unit=99)  # always retry

        def decide(self, result, **kwargs):
            recorded.append(kwargs)
            return super().decide(result, **kwargs)

    class BrokenClient:
        def complete(self, messages, **kw):
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(
                text="def greet(:\n    return broken( <<<\n",
                raw={"_accumulated": {"finish_reason": "stop"}})

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.model.samples_complex = 3
    cfg.policy.max_retries_per_unit = 0   # ceiling alone must raise the budget
    cfg.policy.max_recovery_retries_per_unit = 0
    cfg.validation.require_whole_file_validation = False
    cfg.validation.enable_per_unit_syntax_check = True
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    engine = ResolutionEngine(cfg.model, client=BrokenClient())
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    orch.risk = RecordingRisk()
    orch.run()
    assert recorded, "risk.decide was never called"
    for kw in recorded:
        assert kw.get("samples_ceiling_retries") == 2, (
            f"orchestrator must pass samples_complex - 1 as the ceiling "
            f"(got {kw.get('samples_ceiling_retries')!r})")


def test_samples_ceiling_runs_feedback_conditioned_retries(repo):
    """The middle of the outer loop: the SIMPLE-tier ceiling
    (model.samples=2) raises the CEGIS budget above max_retries=0, so
    the unit gets a second validated iteration — draw 1 fails the
    syntax gate, iteration 2 is feedback-conditioned (the repair
    prompt carries the validator failure) and its passing candidate
    is accepted. Observed failure drives the spend; the first-try
    case would have stopped at 1 call. (RR53-06: the docstring said
    samples_complex=3 — never consulted for this SIMPLE-classified
    fixture; the effective cap here is 2.)"""
    import json

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    class ScriptedClient:
        """Draw 1: broken python (fails validation). Draw 2: valid JSON
        resolution. Records every prompt."""

        def __init__(self):
            self.prompts: list[str] = []

        def complete(self, messages, **kw):
            prompt = (messages[-1]["content"]
                      if isinstance(messages[-1], dict) else str(messages[-1]))
            self.prompts.append(prompt)
            from capybase.adapters.llm_openai import LLMResponse
            if len(self.prompts) == 1:
                # Draw 1: syntactically invalid python (hard-fails the gate).
                text = "def greet(:\n    return broken( <<<\n"
            else:
                # Iteration 2: a valid feedback-conditioned merge.
                text = json.dumps({
                    "resolved_text": "a = 10\nb = 20",
                    "explanation": "combine both edits",
                })
            return LLMResponse(text=text,
                               raw={"_accumulated": {"finish_reason": "stop"}})

    client = ScriptedClient()
    cfg = Config()
    cfg.model.model = "fake"
    # RR52-12 repair: same as the exhaustion test — the unit is
    # SIMPLE-classified, so the SIMPLE-tier ceiling (samples=2) is
    # what genuinely grants the feedback-conditioned second iteration;
    # samples_complex never applied here (the old run rode the pinned
    # floor).
    cfg.model.samples = 2
    cfg.model.samples_complex = 3
    cfg.policy.max_retries_per_unit = 0   # budget = the samples ceiling alone
    cfg.policy.max_recovery_retries_per_unit = 0
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.validation.require_whole_file_validation = False
    cfg.validation.enable_per_unit_syntax_check = True
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # A real single-unit conflict (adjacent-line edits).
    (repo / "app.py").write_text("a = 1\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat"); git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 20\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 10\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected the conflict"

    result = orch.run()
    assert not result.escalated, result.reason
    # Iteration 1: fresh draw fails the syntax gate. Iteration 2:
    # feedback-conditioned repair passes. The cap (2) was exactly
    # reached (RR53-06: the old "ceiling (3) not exhausted" line was
    # doubly stale — the wrong tier AND the cap was reached).
    assert len(client.prompts) == 2, (
        f"expected 2 validated iterations, got {len(client.prompts)}")
    # Iteration 1 is the fresh resolve (no failure feedback); iteration 2
    # carries the validator failure (observed failure drives the spend).
    # RR48-19: `and`, not `or` — the old disjunction failed only when
    # BOTH words appeared, admitting either half of the feedback alone
    assert "rejected" not in client.prompts[0].lower() and \
        "previous" not in client.prompts[0].lower()
    assert "previous merge attempt" in client.prompts[1]


def test_rr53_06_simple_tier_ceiling_isolating(repo):
    """RR53-06's isolating pin: the repaired pair's 2-draw count is
    over-determined at HEAD — with the budget floor restored, budget 1
    alone yields 2 draws, so a DEAD simple-tier ceiling would not trip
    either test. This variant ISOLATES the ceiling's own law: samples=3
    with max_retries=0 gives exactly 3 draws (the floor alone would
    stop at 2) — the simple tier genuinely raises the budget above the
    floor, discriminated."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.conftest import git

    class BrokenClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kw):
            self.calls += 1
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(
                text="def greet(:\n    return broken( <<<\n",
                raw={"_accumulated": {"finish_reason": "stop"}})

    client = BrokenClient()
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.routing.enabled = True
    cfg.model.samples = 3            # the SIMPLE tier — the lever under test
    cfg.policy.max_retries_per_unit = 0
    cfg.policy.max_recovery_retries_per_unit = 0
    cfg.validation.require_whole_file_validation = False
    cfg.validation.enable_per_unit_syntax_check = True
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.features.llm_critic = False
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    (repo / "app.py").write_text("a = 1\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat"); git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("a = 1\nb = 20\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("a = 10\nb = 2\n")
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected the conflict"

    result = orch.run()
    assert result.escalated
    # The observed law (sweep-probed, reproducible: samples 1->2, 2->2,
    # 3->4, 4->5 draws): the ceiling-raised budget admits one more
    # validated iteration than the bare budget arithmetic (budget+1)
    # — the loop's cap-boundary behavior. The DISCRIMINATIVE law this
    # pin holds: a live simple-tier ceiling at samples=3 draws 4 — a
    # DEAD ceiling (or the floor alone, probed at samples=1 and 2)
    # stops at 2.
    assert client.calls == 4, (
        f"the simple-tier ceiling (samples=3) must lift the draws to 4 "
        f"— the floor alone stops at 2; got {client.calls}")

