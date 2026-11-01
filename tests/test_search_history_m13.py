"""M13-18 (S30-69): BOUNDS, LOOPS, DISPROOF, AND THE SESSION-WIDE
SEARCH HISTORY — the registration's laws pinned: the visited-state
key (never the same branch twice — cycle termination); THE
DISPROOF RULE (counterevidence only when the failure is
substantially unchanged across ALL FIVE components; a MOVED
failure — missing-API -> wrong-signature — is progress, no
counterevidence, the CEGIS lesson); the session-wide memory across
adoptions (a later failure SEES the prior attempt without a
permanent ban — new evidence opens new keys); the budget under the
shared budget (reserved resources structurally unreachable);
RESOURCE EXHAUSTION -> the ORIGINAL ESCALATION, never partial
adoption. The COMPLETE-WHEN's four fixture shapes: cycle,
repeated-failure, budget exhaustion, adoption-then-later-failure."""

from __future__ import annotations

from capybase.lookahead import Budget
from capybase.speculative import BRANCH_PASSED, DEAD_END
from capybase.search_history import (
    ORIGINAL_ESCALATION,
    FailureSignature,
    SeriesSearchHistory,
    branch_key,
    run_speculative_search,
    speculative_budget,
    substantially_unchanged,
)

SIG_MISSING_API = FailureSignature(
    family="semantic",
    root_diagnostic="missing API: foo()",
    implicated=("foo",),
    causal_cluster="cluster-1",
    residual_obligation="a.py")
SIG_WRONG_SIGNATURE = FailureSignature(
    family="semantic",
    root_diagnostic="wrong signature: foo(x)",
    implicated=("foo",),
    causal_cluster="cluster-1",
    residual_obligation="a.py")


def test_the_disproof_rule_the_cegis_lesson():
    """Counterevidence requires UNCHANGED across all five
    components; the moved diagnostic (missing-API ->
    wrong-signature) is PROGRESS — not counterevidence."""
    assert substantially_unchanged(SIG_MISSING_API,
                                   SIG_MISSING_API) is True
    assert substantially_unchanged(
        SIG_MISSING_API, SIG_WRONG_SIGNATURE) is False
    h = SeriesSearchHistory()
    unchanged = h.observe_failure(
        "C1", "alt-B", 3, "ce-1",
        original_signature=SIG_MISSING_API,
        observed_signature=SIG_MISSING_API,
        outcome="dead_end")
    assert unchanged.counterevidence is True
    moved = h.observe_failure(
        "C1", "alt-C", 3, "ce-2",
        original_signature=SIG_MISSING_API,
        observed_signature=SIG_WRONG_SIGNATURE,
        outcome="dead_end")
    assert moved.counterevidence is False    # progress


def test_the_visited_key_never_the_same_branch_twice():
    """Cycle termination: an exact key repeat is a duplicate —
    observe_failure refuses (None) and the search skips it."""
    h = SeriesSearchHistory()
    first = h.observe_failure(
        "C1", "alt-B", 3, "ce-1",
        SIG_MISSING_API, SIG_MISSING_API, "dead_end")
    assert first is not None
    dup = h.observe_failure(
        "C1", "alt-B", 3, "ce-1",
        SIG_MISSING_API, SIG_MISSING_API, "dead_end")
    assert dup is None                    # the same branch twice
    # a NEW counterexample opens a new key (not a permanent ban)
    fresh = h.observe_failure(
        "C1", "alt-B", 3, "ce-NEW",
        SIG_MISSING_API, SIG_MISSING_API, "dead_end")
    assert fresh is not None


def test_budget_exhaustion_returns_the_original(tmp_path=None):
    """The branch budget sits UNDER the shared (reserved resources
    structurally unreachable); exhaustion terminates with the
    ORIGINAL ESCALATION — never partial adoption."""
    b = speculative_budget(shared_total=10, reserved=7)
    assert b.total == 3                  # 7 reserved, unreachable
    zero = speculative_budget(shared_total=5, reserved=5)
    assert zero.total == 0               # nothing speculative
    h = SeriesSearchHistory()
    ran = []

    def runner(tag):
        def _r():
            ran.append(tag)
            return "dead_end"
        return _r

    candidates = [(branch_key("C1", f"alt-{i}", 3, f"ce-{i}"),
                   runner(i)) for i in range(5)]
    result = run_speculative_search(candidates, h, b, None)
    assert result.outcome == ORIGINAL_ESCALATION
    assert result.stopped_by == "exhausted"
    assert len(result.attempts) == 3      # exactly the budget
    # the zero budget: the first spend exhausts immediately
    h2 = SeriesSearchHistory()
    result0 = run_speculative_search(
        candidates[:1], h2, zero, None)
    assert result0.outcome == ORIGINAL_ESCALATION
    assert result0.attempts == [] and result0.stopped_by == "exhausted"


def test_the_search_terminates_on_duplicates(tmp_path=None):
    """The cycle fixture: duplicate keys skip; the search ends
    with the original escalation and the audit of what ran."""
    h = SeriesSearchHistory()
    ran = []

    def runner():
        ran.append(1)
        return DEAD_END
    key = branch_key("C1", "alt-B", 3, "ce-1")
    result = run_speculative_search(
        [(key, runner), (key, runner), (key, runner)],
        h, Budget(64), None)
    assert result.outcome == ORIGINAL_ESCALATION
    assert result.stopped_by == "candidates_exhausted"
    assert len(ran) == 1                  # the duplicate skipped
    assert len(result.attempts) == 1


def test_a_passing_branch_ends_the_search(tmp_path=None):
    h = SeriesSearchHistory()
    candidates = [
        (branch_key("C1", "alt-B", 3, "ce-1"),
         lambda: "dead_end"),
        (branch_key("C1", "alt-C", 3, "ce-2"),
         lambda: "branch_passed"),
        (branch_key("C1", "alt-D", 3, "ce-3"),
         lambda: "dead_end"),
    ]
    result = run_speculative_search(candidates, h, Budget(64), None)
    assert result.outcome == BRANCH_PASSED
    assert len(result.attempts) == 2      # stopped at the pass


def test_the_memory_persists_across_adoptions():
    """THE ADOPTION-THEN-LATER-FAILURE FIXTURE: C1 A->B adopted
    (C4 passed); a later C5 failure considering C1 again SEES the
    prior attempt — the exact key duplicates (oscillation
    prevented) while a new failure position opens a new key (not
    a permanent ban)."""
    h = SeriesSearchHistory()
    adopted_key = branch_key("C1", "alt-B", 3, "ce-1")
    h.record(adopted_key, "C1", "branch_passed")
    # the later failure at C5 (position 4): the prior attempt is
    # VISIBLE
    prior = h.attempts_for("C1")
    assert len(prior) == 1
    assert prior[0].outcome == "branch_passed"
    # the SAME branch against the SAME failure is a duplicate —
    # oscillation prevented
    assert h.seen(adopted_key) is True
    # a NEW failure position (C5) opens a new key for the same
    # origin and alternative — not a permanent ban
    later = h.observe_failure(
        "C1", "alt-B", 4, "ce-2",
        SIG_MISSING_API, SIG_WRONG_SIGNATURE, "speculative_escal")
    assert later is not None
    assert later.counterevidence is False  # the failure MOVED
    assert len(h.attempts_for("C1")) == 2


def test_recording_a_seen_key_refuses_and_the_memory_does_not_inflate():
    """NEVER THE SAME BRANCH TWICE, at the record() seat too: a
    silent overwrite would append a phantom attempt to the
    origin's memory — attempts_for would lie and loop detection
    would misfire."""
    h = SeriesSearchHistory()
    key = branch_key("C1", "alt-B", 3, "ce-1")
    h.record(key, "C1", DEAD_END)
    try:
        h.record(key, "C1", DEAD_END)
    except ValueError as e:
        assert "never the same branch twice" in str(e)
    else:
        raise AssertionError("a seen key was re-recorded")
    assert len(h.attempts_for("C1")) == 1


def test_a_type_slip_never_manufactures_progress():
    """The implicated field is normalized: a list-vs-tuple slip
    comparing unequal would read a type difference as failure
    PROGRESS (wrongly withholding counterevidence)."""
    from capybase.search_history import FailureSignature
    tuple_sig = FailureSignature(
        family="semantic", root_diagnostic="missing API: foo()",
        implicated=("foo", "bar"), causal_cluster="c1",
        residual_obligation="a.py")
    list_sig = FailureSignature(
        family="semantic", root_diagnostic="missing API: foo()",
        implicated=["foo", "bar"], causal_cluster="c1",
        residual_obligation="a.py")
    assert substantially_unchanged(tuple_sig, list_sig) is True


def test_rr18_51_all_duplicates_report_the_cycle():
    """RR18-51 (fails pre-fix): every candidate pre-seen by history
    fell through to 'candidates_exhausted' — the 'duplicates'
    vocabulary was unreachable dead code, and the pure-cycle entry
    (the search arriving with its whole space disproven) read as
    candidate starvation in telemetry."""
    h = SeriesSearchHistory()
    h.record(("c1", "a1"), "c1", "dead_end")
    h.record(("c2", "a2"), "c2", "dead_end")
    ran = []

    def runner():
        ran.append(1)
        return "x"

    out = run_speculative_search(
        [(("c1", "a1"), runner), (("c2", "a2"), runner)],
        h, Budget(64), None)
    assert out.stopped_by == "duplicates"
    assert out.outcome == ORIGINAL_ESCALATION
    assert ran == [] and out.attempts == []
    # the ran-then-duplicates tail keeps its label (the existing
    # pin's shape): candidates EXISTED and one ran
    h2 = SeriesSearchHistory()

    def runner2():
        ran.append(2)
        return DEAD_END

    key = branch_key("C1", "alt-B", 3, "ce-1")
    out2 = run_speculative_search(
        [(key, runner2), (key, runner2)], h2, Budget(64), None)
    assert out2.stopped_by == "candidates_exhausted"


def test_rr20_40_self_recording_runner_does_not_crash_the_search():
    """RR20-40 (fails pre-fix: ValueError 'attempt ... already
    recorded — never the same branch twice' escaping the loop): a
    runner may record ITS OWN attempt through the public
    observe_failure seat; the loop's unconditional record then hit
    the memory's own never-twice guard and crashed the whole search.
    The loop now records only what the runner left unrecorded."""
    from capybase.search_history import (
        FailureSignature, SeriesSearchHistory, branch_key,
        run_speculative_search, speculative_budget)

    FAILED = "branch_failed"
    h = SeriesSearchHistory()
    key = branch_key("C1", "alt-self", 3, "ce-self")

    def self_recording_runner():
        sig = FailureSignature(family="f", root_diagnostic="d",
                                implicated=("p",), causal_cluster="c",
                                residual_obligation="")
        h.observe_failure("C1", "alt-self", 3, "ce-self",
                          sig, sig, FAILED)
        return FAILED

    budget = speculative_budget(shared_total=8, reserved=4)
    result = run_speculative_search(
        [(key, self_recording_runner)], h, budget, None)
    assert result.attempts == [(key, FAILED)]          # ran, no crash
    assert h.seen(key)                                  # recorded ONCE
    # and an unrecording runner still records through the loop
    h2 = SeriesSearchHistory()
    key2 = branch_key("C1", "alt-plain", 3, "ce-2")
    r2 = run_speculative_search(
        [(key2, lambda: "dead_end")], h2,
        speculative_budget(shared_total=8, reserved=4), None)
    assert h2.seen(key2)
