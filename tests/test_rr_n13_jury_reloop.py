"""RR-N-13 (REVIEW-REPORT round 2, HIGH): the jury-driven comment re-loop
dropped its counterexample seeds at the orchestrator seam (attempt 0
started feedback-blind), restarted from the jury-REJECTED comment buffer
instead of the frozen pre-comment one, and failed OPEN on exhaustion (the
None coalesced by ``or buffer`` — the exact RR-F-39 pattern fixed for the
human_review route but not this one).
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from capybase.comment_reconciler import (
    LedgerEntry,
    run_comment_cegis,
)
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


# ---------------------------------------------------------------------------
# leg 1: the seeds ride the G2 feedback channel (attempt 0's prompt)
# ---------------------------------------------------------------------------


def _frontier():
    from capybase.adapters.comment_classifier import CommentClass
    return [LedgerEntry(
        lineage_id="LC1", version="resolved",
        text="// MUST NOT retry authentication failures",
        cls=CommentClass.DEFERRED, start=0, end=40,
    )]


def _seed():
    from capybase.comment_verifiers import CommentFailure, STALE_IDENTIFIER
    return CommentFailure(
        kind=STALE_IDENTIFIER, lineage_id="LC1",
        message="SEED-MARKER: the disputed claim must be addressed",
    )


def test_rr_n13_seeds_thread_into_attempt_zero_prompt():
    """The seed failure appears in the FIRST attempt's prompt (the §8
    '### prior-attempt feedback' block) — previously the seeds never
    reached the CEGIS at all."""
    prompts: list[str] = []

    def _propose(prompt: str) -> str:
        prompts.append(prompt)
        return "NOT-JSON"          # unparseable → the loop breaks; prompts kept
    run_comment_cegis(
        buffer="def f():\n    pass\n", frontier=_frontier(),
        base="b", current="c", replayed="r", lang="python",
        propose=_propose, budget=1,
        seed_failures=[_seed()],
    )
    assert prompts, "the loop never asked the model"
    assert "prior-attempt feedback" in prompts[0]
    assert "SEED-MARKER" in prompts[0]


def test_rr_n13_without_seeds_attempt_zero_has_no_feedback_block():
    """The control: without seeds, attempt 0 carries no feedback block."""
    prompts: list[str] = []

    def _propose(prompt: str) -> str:
        prompts.append(prompt)
        return "NOT-JSON"
    run_comment_cegis(
        buffer="def f():\n    pass\n", frontier=_frontier(),
        base="b", current="c", replayed="r", lang="python",
        propose=_propose, budget=1,
    )
    assert prompts
    assert "prior-attempt feedback" not in prompts[0]


def test_rr_n13_seeds_forwarded_at_both_orchestrator_seams():
    """The wiring: _jury_driven_comment_reloop passes seeds to
    _run_comment_pass, and _run_comment_pass passes seed_failures to
    run_comment_cegis."""
    assert "seeds=seeds" in inspect.getsource(
        Orchestrator._jury_driven_comment_reloop)
    assert "seed_failures=seeds" in inspect.getsource(
        Orchestrator._run_comment_pass)


# ---------------------------------------------------------------------------
# legs 2 + 3: the enforcement seam (FakeOrch, reloop stubbed)
# ---------------------------------------------------------------------------


def _counterexample_outcome():
    from capybase.jury_enforce import (
        CommentCounterexample, CommentCounterexampleOutcome,
    )
    return CommentCounterexampleOutcome(
        route="comment_counterexample", claim_id="c1", lineage_id="LC1",
        effective_verdict="contradicted", reason="disputed claim",
        counterexample=CommentCounterexample(
            lineage_id="LC1", claim_id="c1",
            disputed_claim="the invariant",
            verdict_category="CONTRADICTED",
            disposition="remove",
            validation_failure="the precise failure to address",
        ),
    )


class _FakeOrch:
    step = 1

    def __init__(self, blocks=True, reloop_result="ADOPTED"):
        from capybase.config import Config
        self.config = Config()
        self.config.future.jury_human_review_blocks = blocks
        self.journal = _Journal()
        self._reloop_calls: list = []
        self._reloop_result = reloop_result
        self._bundles: list = []

    def _jury_driven_comment_reloop(
            self, path, buffer, accepted, units, language, original,
            seeds, budget):
        self._reloop_calls.append(
            {"buffer": buffer, "seeds": list(seeds or []), "budget": budget})
        # RR38-96 MOVED CONTRACT: the re-loop returns (buffer, final
        # outcome) so the caller can re-adjudicate the disputed
        # lineages; a success also carries a plan-shaped outcome.
        if self._reloop_result is None:
            return None, None
        from types import SimpleNamespace
        return self._reloop_result, SimpleNamespace(
            succeeded=True, buffer=self._reloop_result,
            final_plan=SimpleNamespace(actions=[]), last_feedback=[])

    def _run_jury(self, *a, **kw):
        # RR38-96's re-jury seam (the seat rides the RR30-50 wrapper
        # since the review round 2): nothing still contradicted here
        return []

    def _write_jury_review_bundle(self, path, outcomes, reason_override=None):
        self._bundles.append((path, reason_override))


_FakeOrch._apply_jury_enforcement = (
    next(c.__dict__["_apply_jury_enforcement"]
             for c in Orchestrator.__mro__
             if "_apply_jury_enforcement" in c.__dict__))


def test_rr_n13_reloop_adopts_and_gets_the_seeds_and_frozen_base():
    orch = _FakeOrch(reloop_result="ADOPTED")
    out = orch._apply_jury_enforcement(
        "f.py", "REJECTED-COMMENTS", [], [], "python", "orig",
        [_counterexample_outcome()],
        pre_comment_buffer="FROZEN-PRE-COMMENT",
    )
    assert out == "ADOPTED"
    assert len(orch._reloop_calls) == 1
    # leg 1: the counterexample reached the re-loop as a seed
    assert orch._reloop_calls[0]["seeds"], "seeds dropped at the seam"
    # leg 2: the restart base is the FROZEN buffer, not the rejected one
    assert orch._reloop_calls[0]["buffer"] == "FROZEN-PRE-COMMENT"
    assert not getattr(orch, "_jury_blocked_paths", set())


def test_rr_n13_exhaustion_blocks_and_latches_in_enforce_mode():
    """Leg 3: the re-loop's None latches _jury_blocked_paths (the RR-F-39
    channel), writes the bundle, and returns None — the old `or buffer`
    coalesced the block away and staged the file."""
    orch = _FakeOrch(blocks=True, reloop_result=None)
    out = orch._apply_jury_enforcement(
        "f.py", "REJECTED-COMMENTS", [], [], "python", "orig",
        [_counterexample_outcome()],
        pre_comment_buffer="FROZEN-PRE-COMMENT",
    )
    assert out is None
    assert "f.py" in orch._jury_blocked_paths
    # RR-N-13 review: the exhaustion bundle names the COUNTEREXAMPLE
    # claims (the default payload filters for human_review routes and
    # used to read "0 claim(s)" with empty reasons).
    assert len(orch._bundles) == 1
    _path, _reason = orch._bundles[0]
    assert _reason and "c1" in _reason and "exhausted" in _reason
    names = [n for n, _p in orch.journal.events]
    assert "jury_enforce_blocked" in names


def test_rr_n13_exhaustion_advisory_in_observe_mode():
    """Observe mode (jury_human_review_blocks=False): the exhaustion is
    advisory — the buffer stands, NO latch, NO bundle."""
    orch = _FakeOrch(blocks=False, reloop_result=None)
    out = orch._apply_jury_enforcement(
        "f.py", "KEEP-ME", [], [], "python", "orig",
        [_counterexample_outcome()],
        pre_comment_buffer="FROZEN",
    )
    assert out == "KEEP-ME"
    assert not getattr(orch, "_jury_blocked_paths", set())
    assert not orch._bundles
    names = [n for n, _p in orch.journal.events]
    assert "jury_comment_cegis_exhausted_advisory" in names


def test_rr_n13_no_pre_comment_buffer_falls_back_to_current():
    """After a §10 code reopen the caller passes None — the re-loop's base
    is the post-reopen buffer (newer code), documented at the seam."""
    orch = _FakeOrch(reloop_result="ADOPTED")
    orch._apply_jury_enforcement(
        "f.py", "POST-REOPEN", [], [], "python", "orig",
        [_counterexample_outcome()],
        pre_comment_buffer=None,
    )
    assert orch._reloop_calls[0]["buffer"] == "POST-REOPEN"


def test_an_in_enforcement_code_reopen_landing_moves_the_reloop_base():
    """One enforcement can carry a code reopen and a comment
    counterexample — ordinary for a multi-comment file, since claims are
    routed per claim. The reopen's re-resolve lands inside the
    enforcement and moves the buffer; the re-loop's base is computed
    before the enforcement runs, so it still named the pre-comment code:
    the case the caller's own fix was written for, one leg along. The
    re-loop then reconciled from the pre-comment code, its result
    overwrote the buffer, and the shipped text was the code the quorum
    condemned with repaired comments on top — and the landed repair was
    gone. Where the reopen landed, the base is the post-reopen buffer."""
    from capybase.jury_enforce import CodeReopenOutcome
    orch = _FakeOrch(reloop_result="ADOPTED")
    resolved_from = []
    orch._resolve_comment_contract_conflicts = (
        lambda path, buffer, accepted, units, language, requests:
        resolved_from.append(buffer) or "POST-REOPEN")
    reopen = CodeReopenOutcome(
        route="code_reopen", claim_id="c2", lineage_id="LC2",
        effective_verdict="contradicted", reason="the witness failed",
        contract_text="the invariant", anchor_symbol="f")
    out = orch._apply_jury_enforcement(
        "f.py", "PRE-COMMENT-CODE", [], [], "python", "orig",
        [reopen, _counterexample_outcome()],
        pre_comment_buffer="PRE-COMMENT-CODE",
    )
    assert resolved_from == ["PRE-COMMENT-CODE"]   # the reopen was asked
    assert orch._reloop_calls[0]["buffer"] == "POST-REOPEN"
    assert out == "ADOPTED"


# ---------------------------------------------------------------------------
# RR-N-61: the latch is STEP-scoped — the next step's reset clears it
# ---------------------------------------------------------------------------


class _StepResetOrch(_FakeOrch):
    """_FakeOrch plus just enough collaborators for the REAL
    ``_resolve_step`` to run its head: both rescue enables off and an
    unescalated empty-units gather, so the method returns at the 'no
    conflict units' early return — git is never touched. The step's
    stashes reset through the real ``_reset_step_state`` before it, as
    the run loop enters a step."""

    def __init__(self):
        super().__init__(blocks=True, reloop_result=None)
        self.out_lines: list[str] = []
        self.gather_calls = 0

    def _replay_planner_enabled(self):
        return False

    def _patch_map_transport_enabled(self):
        return False

    def _clear_history_caches(self):
        pass

    def _gather_step(self):
        from capybase.orchestrator import StepResult
        self.gather_calls += 1
        return StepResult(step_index=self.step,
                          escalated=False, units_by_path={})

    def out(self, msg):
        self.out_lines.append(msg)


_StepResetOrch._reset_step_state = Orchestrator.__dict__["_reset_step_state"]
_StepResetOrch._resolve_step = Orchestrator.__dict__["_resolve_step"]


def test_rr_n61_the_jury_latch_is_cleared_by_the_next_resolve_step():
    """RR-N-61: the RR-F-39 latch stopped THIS step's staging — it must
    not outlive the step. The next step opens with ``_reset_step_state``,
    which clears it, so a later step touching the same path (e.g. after
    the interactive fallback resolved the escalated step) faces a fresh
    jury pass, not the old step's frozen-code escalation resurrected
    without a new verdict."""
    orch = _StepResetOrch()
    out = orch._apply_jury_enforcement(
        "f.py", "REJECTED-COMMENTS", [], [], "python", "orig",
        [_counterexample_outcome()],
        pre_comment_buffer="FROZEN-PRE-COMMENT",
    )
    assert out is None
    assert "f.py" in orch._jury_blocked_paths  # the pre-state: latched

    # The NEXT step, as the run loop enters it: the step's stashes are
    # reset, then the real _resolve_step returns at the no-units early
    # return (git untouched).
    orch._reset_step_state()
    result = orch._resolve_step()
    assert orch.gather_calls == 1
    assert not result.escalated
    assert any("no conflict units" in line for line in orch.out_lines)

    # The latch did not survive the step boundary.
    assert orch._jury_blocked_paths == set()


# ---------------------------------------------------------------------------
# the repeated-counterexample early-stop: the seeds are minted as
# JURY_<category>, the loop's feedback kinds are the verifiers'
# vocabulary — the stop compares the lineage_id sets both sides carry.
# ---------------------------------------------------------------------------


def test_reloop_repeated_counterexample_stops_on_lineage_not_kind():
    """(fails pre-fix): the early-stop compared each new failure's
    `kind` with the seed's — two disjoint vocabularies (JURY_CONTRADICTED
    vs STALE_IDENTIFIER), so it could never hold: every exhausted
    objection re-ran the full budget (a full comment pass with a model
    call each) and the journal's "repeated identical counterexample"
    reason could not be emitted."""
    from capybase.comment_verifiers import CommentFailure, STALE_IDENTIFIER

    class _ReloopOrch:
        step = 1

        def __init__(self):
            self.journal = _Journal()
            self.pass_calls = 0

        def _run_comment_pass(self, path, buffer, accepted, original,
                              units, language, seeds=None):
            self.pass_calls += 1
            return SimpleNamespace(
                succeeded=False, buffer=buffer + "~",
                last_feedback=[CommentFailure(
                    kind=STALE_IDENTIFIER, lineage_id="LC1",
                    message="the verifier's own vocabulary")])

    orch = _ReloopOrch()
    seeds = [CommentFailure(
        kind="JURY_CONTRADICTED", lineage_id="LC1",
        message="the jury's counterexample")]
    out = Orchestrator._jury_driven_comment_reloop(
        orch, "f.py", "BUF", [], [], "python", "orig", seeds, budget=3)
    assert out == (None, None)
    assert orch.pass_calls == 1   # one repeated objection, one pass
    (payload,) = [p for n, p in orch.journal.events
                  if n == "jury_comment_cegis_exhausted"]
    assert payload["reason"] == "repeated identical counterexample"


def test_reloop_still_runs_the_budget_when_the_lineages_differ():
    """The control: genuinely new objections (different lineages) are
    progress — the loop runs its budget and reports exhaustion."""
    from capybase.comment_verifiers import CommentFailure, STALE_IDENTIFIER

    class _ReloopOrch:
        step = 1

        def __init__(self):
            self.journal = _Journal()
            self.pass_calls = 0

        def _run_comment_pass(self, path, buffer, accepted, original,
                              units, language, seeds=None):
            self.pass_calls += 1
            return SimpleNamespace(
                succeeded=False, buffer=buffer + "~",
                last_feedback=[CommentFailure(
                    kind=STALE_IDENTIFIER,
                    lineage_id=f"LC{self.pass_calls + 1}",
                    message="a new lineage disputes each round")])

    orch = _ReloopOrch()
    seeds = [CommentFailure(
        kind="JURY_CONTRADICTED", lineage_id="LC1",
        message="the jury's counterexample")]
    out = Orchestrator._jury_driven_comment_reloop(
        orch, "f.py", "BUF", [], [], "python", "orig", seeds, budget=3)
    assert out == (None, None)
    assert orch.pass_calls == 3
    (payload,) = [p for n, p in orch.journal.events
                  if n == "jury_comment_cegis_exhausted"]
    assert payload["reason"] == "budget exhausted"
