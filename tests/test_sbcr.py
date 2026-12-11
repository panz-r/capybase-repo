"""Tests for SBCR: Search-Based Combination Resolution.

SBCR is a *candidate generator*, not a decider. RR55-14: the fitness is
CONSTANT over the order-preserving interleaving space, so there is NO
search — the resolver proposes the DETERMINISTIC union (ours' lines
then theirs') through the fitness floor. Its output is ALWAYS validated
by the orchestrator before acceptance — so these unit tests pin the
generator's behavior, and the orchestrator integration test
(test_sbcr_orchestrator.py) proves the validation gate is the real
safety mechanism.

Key contract points tested:
1. Both-sides-add → recovers the union (the canonical combination case).
2. One side empty → declines (degenerate; structural resolver handles it).
3. SBCR never fires on modification conflicts at all — the safe-by-SCOPE
   header law (a contradictory pair is out of scope BEFORE proposing;
   proposes-and-validation-disposes covers what scope lets through).
4. The real laws of the deterministic resolver: the union outcome, the
   closed-form constant fitness, constant-vs-floor acceptance, and the
   inertness of every former search-shaping parameter.
5. Fitness is symmetric and bounded.
"""

from __future__ import annotations

import pytest

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.sbcr import (
    CombinationResolution,
    _search_blocks,
    balance,
    fitness,
    resolve_by_combination_search,
)


def _unit(current: str, replayed: str, base: str = "") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=0, path="f.py", unit_id="u",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base,
    )


# ---------------------------------------------------------------------------
# Fitness
# ---------------------------------------------------------------------------


def test_fitness_identical_to_both_parents_is_maximal():
    lines = ["a", "b"]
    assert fitness(lines, lines, lines) == 1.0


def test_fitness_disjoint_from_one_parent_under_char_gestalt():
    # Character-level Gestalt: candidate matches ours exactly (1.0) but shares
    # only the newline separator with theirs. Line-level difflib would give 0.0
    # for the disjoint side (fitness 0.5); char-level shares the "\n" between
    # "a\nb" and "x\ny" → 2/6 ≈ 0.333, so fitness = mean(1.0, 0.333) ≈ 0.667.
    cand = ["a", "b"]
    ours = ["a", "b"]
    theirs = ["x", "y"]
    assert fitness(cand, ours, theirs) == pytest.approx(0.667, abs=0.01)


def test_fitness_is_symmetric_in_parents():
    cand = ["a", "x"]
    ours = ["a", "b"]
    theirs = ["x", "y"]
    assert fitness(cand, ours, theirs) == pytest.approx(fitness(cand, theirs, ours))


def test_fitness_empty_equal_parents_is_one():
    assert fitness([], [], []) == 1.0


# ---------------------------------------------------------------------------
# Balance: the §4.2 routing signal (SBCR wins balanced, LLM wins imbalanced)
# ---------------------------------------------------------------------------


def test_balance_perfectly_balanced():
    # Equal non-blank line counts on both sides → 1.0.
    assert balance(_unit("a\nb", "c\nd", base="")) == 1.0
    assert balance(_unit("x", "y", base="")) == 1.0


def test_balance_heavily_imbalanced():
    # 1 line vs 8 lines → 1/8 = 0.125.
    assert balance(_unit("x", "a\nb\nc\nd\ne\nf\ng\nh", base="")) == pytest.approx(0.125)


def test_balance_moderate():
    # 2 vs 5 → 0.4.
    assert balance(_unit("a\nb", "c\nd\ne\nf\ng", base="")) == pytest.approx(0.4)


def test_balance_ignores_blank_lines():
    # Blank lines don't count toward size, so balance is over content lines.
    assert balance(_unit("a\n\n", "b\n", base="")) == 1.0  # 1 content line each


def test_balance_zero_when_one_side_empty():
    # Degenerate: SBCR declines on empty sides anyway; balance is 0.0.
    assert balance(_unit("a", "", base="")) == 0.0
    assert balance(_unit("", "a", base="")) == 0.0


def test_balance_reads_the_accessor_grain_the_vector_derives_from():
    """(fails pre-fix): balance measured the RAW marker sides while
    conflict_features derived its balance from the accessor's texts
    (the diff3-refined triple when present) — a refined hunk narrower
    than its marker block carried two balances in one run, and the
    accept gate's number could contradict the unit's own feature
    vector across the threshold (defer on a number the vector calls
    balanced, or accept against it). The gate's balance reads the
    same grain the vector does."""
    u = _unit("a\nb", "\n".join(f"r{i}" for i in range(10)), base="b0")
    u.structural_metadata["diff3_refined"] = {
        "current": "a\nb\nc",
        "base": "b0",
        "replayed": "r0\nr1\nr2",
    }
    # raw grain: 2 vs 10 -> 0.2 (imbalanced — would defer to the LLM);
    # refined grain: 3 vs 3 -> 1.0 (balanced — would accept): the two
    # grains straddle any sane accept threshold.
    from capybase.conflict_extractor import conflict_features
    feats = conflict_features(u)
    assert feats["balance"] == pytest.approx(1.0)
    assert balance(u) == feats["balance"]


# ---------------------------------------------------------------------------
# Search space
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Both-sides-add: the canonical combination case
# ---------------------------------------------------------------------------


def test_both_sides_add_recovers_union():
    # base empty; ours adds two imports, theirs adds two different imports.
    # The correct resolution is the union (4 lines, some order).
    r = resolve_by_combination_search(_unit("import a\nimport b", "import c\nimport d"))
    assert r.resolved
    text_lines = r.text.splitlines()
    # All four lines present (combination, not a one-sided pick).
    assert set(text_lines) == {"import a", "import b", "import c", "import d"}
    assert len(text_lines) == 4
    # Order is preserved within each side.
    assert text_lines.index("import a") < text_lines.index("import b")
    assert text_lines.index("import c") < text_lines.index("import d")


def test_both_sides_add_fitness_above_floor():
    r = resolve_by_combination_search(_unit("a = 1", "b = 2"))
    assert r.resolved
    # A clean 2+2 combination sits around 0.67 (matches both parents ~2/3).
    assert r.fitness > 0.6


# ---------------------------------------------------------------------------
# Decline cases
# ---------------------------------------------------------------------------


def test_one_side_empty_declines():
    # Degenerate: only one side has lines → the structural resolver / LLM
    # handles this; SBCR adds no value and declines rather than echoing a side.
    r = resolve_by_combination_search(_unit("x = 1", ""))
    assert not r.resolved
    assert r.text is None


def test_both_sides_empty_declines():
    r = resolve_by_combination_search(_unit("", ""))
    assert not r.resolved


# ---------------------------------------------------------------------------
# Scope guard: SBCR fires ONLY on addition conflicts (empty base)
#
# SBCR's search space is *combination* resolutions: both sides
# ADD content. On a *modification* conflict (both sides changed a shared base
# line), the space includes semantically-wrong concatenations (two contradictory
# lines, last-wins — which can even be syntactically valid, e.g. the second
# assignment shadows the first). So SBCR refuses to propose whenever the base is
# non-empty. This makes SBCR safe-by-SCOPE, not just safe-by-validation.
# ---------------------------------------------------------------------------


def test_declines_on_modification_conflict_nonempty_base():
    # Both sides changed the SAME line differently; base non-empty → decline.
    # (validation never even sees a candidate; the LLM handles it.)
    r = resolve_by_combination_search(_unit("x = 2", "x = 3", base="x = 1"))
    assert not r.resolved
    assert r.text is None


def test_declines_on_multiline_modification_conflict():
    base = "def f():\n    return 1"
    current = "def f():\n    return 2"
    replayed = "def f():\n    return 3"
    r = resolve_by_combination_search(_unit(current, replayed, base=base))
    assert not r.resolved


def test_fires_on_addition_conflict_empty_base():
    # base empty: both sides added distinct content → SBCR's domain.
    r = resolve_by_combination_search(_unit("import sys", "import json", base=""))
    assert r.resolved
    assert "import sys" in r.text and "import json" in r.text


def test_uses_diff3_refined_base_when_present():
    # The raw marker base may over-include context lines (e.g. `import os`) that
    # aren't part of the conflict. The diff3-refined base is the true minimal
    # ancestor region. SBCR must use the refined base for the scope check.
    u = _unit("import sys", "import json", base="import os")  # raw base non-empty
    # ...but diff3 refinement says the real conflict base is empty (an addition):
    u.structural_metadata["diff3_refined"] = {"current": "import sys",
                                              "base": "",
                                              "replayed": "import json"}
    r = resolve_by_combination_search(u)
    assert r.resolved  # refined base empty → addition → SBCR fires
    assert "import sys" in r.text and "import json" in r.text


def test_high_floor_rejects_low_fitness_combinations():
    # With a demanding floor, even a real addition is declined. This confirms
    # `floor` is the acceptance threshold, not just a tie-breaker.
    r = resolve_by_combination_search(_unit("a = 1", "b = 2", base=""), floor=0.99)
    assert not r.resolved


# ---------------------------------------------------------------------------
# RR55-14 — the deterministic union: the real laws of the resolver
# (the former exhaustive/hill/stagnation seats, rewritten per §12.14;
# the six RR55-02/04/09 inert-fixture seats are subsumed — the laws
# they NAMED are now the laws that run)
# ---------------------------------------------------------------------------


def test_rr55_14_outcome_is_the_deterministic_union():
    """§12.14(a): the raw outcome is OURS' lines then THEIRS' — the
    order-preserving union, both sides contiguous, at ANY size (the
    former exhaustive branch's all-ties first-win WAS this
    concatenation; the former hill branch returned its first random
    draw for the same constant fitness — RR55-02/04's fixtures were
    inert because the parameters were dead in production too)."""
    # small (former exhaustive territory: 3+3 blocks, space 20)
    r = resolve_by_combination_search(_unit("o1\no2\no3", "t1\nt2\nt3"))
    assert r.resolved
    assert r.text.splitlines() == ["o1", "o2", "o3", "t1", "t2", "t3"]
    # large (former hill territory: blank-separated, space C(16,8) >
    # the old 1024 threshold)
    ours = "\n\n".join(f"o{i}" for i in range(8))
    theirs = "\n\n".join(f"t{i}" for i in range(8))
    r2 = resolve_by_combination_search(_unit(ours, theirs))
    expected = [f"o{i}" for i in range(8)] + [f"t{i}" for i in range(8)]
    assert r2.resolved
    assert [ln for ln in r2.text.splitlines() if ln.strip()] == expected


def test_rr55_14_fitness_is_the_closed_form_constant():
    """§12.14(c): fitness is the closed-form constant of the side
    lengths — every order-preserving interleaving scores identically
    (each side's joined text is a subsequence of every interleaving,
    so both LCS terms are the full side lengths), and the resolver's
    REPORTED fitness is that same constant. The interleavings are
    enumerated test-side (the production enumerator is deleted with
    the search)."""
    def _interleavings(ours, theirs):
        if not ours:
            yield list(theirs)
            return
        if not theirs:
            yield list(ours)
            return
        head_o, *rest_o = ours
        for rest in _interleavings(rest_o, theirs):
            yield [head_o, *rest]
        head_t, *rest_t = theirs
        for rest in _interleavings(ours, rest_t):
            yield [head_t, *rest]

    from capybase.diff import char_ratio
    for ours, theirs in (
        (["int a = 1;", "int b = 2;", "int c = 3;"],
         ["return a + b;", "log(c);"]),
        (["def x():", "    return 1"], ["def y():", "    return 2", "z = 3"]),
        (["o1", "o2", "o3", "o4"], ["t1", "t2", "t3"]),
    ):
        vals = {round(fitness(c, ours, theirs), 12)
                for c in _interleavings(ours, theirs)}
        # exactly ONE distinct value over the whole space
        assert len(vals) == 1, vals
        (const,) = vals
        # ...and it IS the closed form of the side lengths
        jo = "\n".join(ours)
        jt = "\n".join(theirs)
        jc = jo + "\n" + jt
        expected = (char_ratio(jc, jo) + char_ratio(jc, jt)) / 2.0
        assert const == pytest.approx(expected)
        # the resolver reports the same constant
        r = resolve_by_combination_search(_unit("\n".join(ours), "\n".join(theirs)))
        assert r.fitness == pytest.approx(const)


def test_rr55_14_floor_gate_is_constant_vs_floor():
    """§12.14(d): the floor gate — the constant compared to the floor.
    A balanced both-sides addition (~0.65) clears the production floor
    0.6; a 1-vs-50-line skew (0.515) declines below it."""
    balanced = resolve_by_combination_search(_unit("a = 1", "b = 2"))
    assert balanced.resolved and balanced.fitness > 0.6
    skew = resolve_by_combination_search(
        _unit("x = 1;", "\n".join(f"v{i} = {i};" for i in range(50))))
    assert not skew.resolved
    assert "floor" in skew.skip_reason


def test_rr55_14_search_parameters_are_inert():
    """RR55-02/04/09 subsumed: every former search-shaping parameter
    (seed / max_iterations / stagnation_limit / max_time) is
    functionally decorative — the SAME text and fitness under any
    values (the former :298/:312/:325/:392 seats were can't-fail pins
    named for these laws because the fixtures never reached the branch
    that read them; the laws themselves are now literally true)."""
    ours = "\n\n".join(f"o{i}a()\no{i}b();" for i in range(7))
    theirs = "\n\n".join(f"t{i}a()\nt{i}b();" for i in range(7))
    results = set()
    for kwargs in (
        {"seed": 1}, {"seed": 2}, {"seed": 42},
        {"max_iterations": 1}, {"max_iterations": 10 ** 9},
        {"stagnation_limit": 1}, {"stagnation_limit": 10000},
        {"max_time": 1e-9}, {"max_time": 15.0},
        {"seed": 7, "max_iterations": 0, "stagnation_limit": 0,
         "max_time": 0.0},
    ):
        r = resolve_by_combination_search(_unit(ours, theirs), **kwargs)
        results.add((r.text, round(r.fitness, 12)))
    assert len(results) == 1, results


def test_rr55_14_one_fitness_evaluation_per_search(monkeypatch):
    """The deletion's own witness: exactly ONE fitness evaluation runs
    per block search regardless of budget (the former hill burned up
    to 2000 evals / 15s to return its first random draw — RR55-09's
    max_time seat was a can't-fail pin because the fixture never
    reached the branch that read the budget; the budget now provably
    does not exist)."""
    import capybase.sbcr as _S
    calls = {"n": 0}
    real = _S.fitness

    def _counting(cand, o, t):
        calls["n"] += 1
        return real(cand, o, t)

    monkeypatch.setattr(_S, "fitness", _counting)
    for budget in (1, 500, 10 ** 9):
        calls["n"] = 0
        res, fit = _search_blocks(
            [f"o{i}" for i in range(12)], [f"t{i}" for i in range(12)],
            floor=0.0, max_iterations=budget,
            stagnation_limit=10 ** 9, max_time=100.0)
        assert res is not None and fit > 0.0
        assert calls["n"] == 1, (budget, calls["n"])


def test_rr55_14_long_sides_resolve_promptly_without_a_search():
    """RR55-09's max_time seat, re-pinned on the real law: a 20+20
    conflict (formerly the hill's territory) resolves in one
    evaluation's time — there is no loop for a budget to bound."""
    import time as _time
    ours = "\n".join(f"o{i}" for i in range(20))
    theirs = "\n".join(f"t{i}" for i in range(20))
    t0 = _time.monotonic()
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=1, max_time=0.05, max_iterations=10 ** 9)
    elapsed = _time.monotonic() - t0
    assert r.resolved
    assert elapsed < 0.5, elapsed  # no search ran at all
    assert isinstance(r.fitness, float)


# ---------------------------------------------------------------------------
# Result shape
# ---------------------------------------------------------------------------


def test_resolved_text_has_no_markers():
    r = resolve_by_combination_search(_unit("a = 1", "b = 2"))
    assert r.resolved
    assert "<<<" not in r.text and "===" not in r.text and ">>>" not in r.text


def test_unresolved_result_carries_fitness_for_journaling():
    # Even when declined, the fitness of the best-seen candidate is returned so
    # the orchestrator can journal why SBCR passed.
    r = resolve_by_combination_search(_unit("a = 1", "b = 2"), floor=0.99)
    assert not r.resolved
    assert isinstance(r.fitness, float)


# ---------------------------------------------------------------------------
# Character-level Gestalt fitness + union-constrained search (§4.1/§4.3)
# ---------------------------------------------------------------------------


def test_fitness_uses_character_level_gestalt():
    # At character granularity, two sides that share NO lines but share common
    # characters (the newline, shared tokens) score nonzero — the line-level
    # metric would return 0.0 here. This distinguishes char-level from
    # line-level and documents the metric switch (arXiv:2605.16646 §4.1).
    cand = ["import os"]
    theirs = ["import re"]
    # "import os" vs "import re" share "import " (7 chars) + the whole is short.
    # Line-level ratio would be 0.0 (no line matches); char-level > 0.0.
    from capybase.sbcr import _ratio
    assert _ratio(cand, theirs) > 0.0
    # RR55-07: the FITNESS discriminator too (the old seat never called
    # fitness — a fitness that stopped routing through _ratio passed):
    # identical to one parent, char-similar to the other — the mean
    # rides the char-level ratio, not a line-level 0-or-1.
    assert fitness(cand, cand, theirs) == pytest.approx(
        (1.0 + _ratio(cand, theirs)) / 2.0)
    assert fitness(cand, cand, theirs) > 0.5


def test_the_union_never_drops_a_side():
    """The union law (the §4.3 truncation fix; formerly
    test_hill_climb_never_drops_a_side_union — renamed: there is no
    hill to climb, RR55-14): the proposal keeps EVERY line from both
    sides — structurally, under determinism (the concatenation IS the
    union; no candidate could ever truncate)."""
    ours = "\n".join(f"o{i}" for i in range(8))
    theirs = "\n".join(f"t{i}" for i in range(8))
    for seed in (1, 42, 12345):
        r = resolve_by_combination_search(_unit(ours, theirs), seed=seed)
        assert r.resolved
        lines = r.text.splitlines()
        # Full union: all 16 lines present, no side truncated.
        assert set(lines) == {f"o{i}" for i in range(8)} | {f"t{i}" for i in range(8)}
        assert len(lines) == 16


def test_search_produces_full_union_not_subset():
    # RR57-08(a): the deterministic UNION (RR55-14) — the exhaustive
    # interleaving search this docstring once taught is DELETED; the
    # result carries ALL lines from both sides by construction (full
    # union, not subsets). This test verifies exactly that property.
    ours = "x = 1"
    theirs = "\n".join(f"v{i} = {i}" for i in range(6))
    r = resolve_by_combination_search(
        _unit(ours, theirs), floor=0.0,
    )
    assert r.resolved, f"should resolve with floor=0: {r.skip_reason}"
    for line in ours.split("\n"):
        assert line in r.text, f"missing ours line: {line!r}"
    for line in theirs.split("\n"):
        assert line in r.text, f"missing theirs line: {line!r}"


def test_time_budget_terminates_long_search():
    """RR55-09's max_time seat, re-pinned on the real law (the old
    flat fixture took the exhaustive branch, which never read
    max_time — probed byte-identical outcomes at 1e-9 vs 15.0): there
    IS no search for a budget to bound — a 20+20 conflict resolves in
    one evaluation's time, deterministically, whatever the budget
    says."""
    ours = "\n".join(f"o{i}" for i in range(20))
    theirs = "\n".join(f"t{i}" for i in range(20))
    import time as _time
    t0 = _time.monotonic()
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=1, max_time=0.05, max_iterations=10**9,
    )
    elapsed = _time.monotonic() - t0
    assert elapsed < 0.5, elapsed  # no search ran at all
    assert r.resolved and isinstance(r.fitness, float)
    # and the budget is inert: the same text at 1e-9 and 15.0
    r_fast = resolve_by_combination_search(_unit(ours, theirs), max_time=1e-9)
    r_slow = resolve_by_combination_search(_unit(ours, theirs), max_time=15.0)
    assert r_fast.text == r_slow.text and r_fast.fitness == r_slow.fitness


def test_skip_reason_populated_on_modification_conflict():
    # The decline reason threads through so the orchestrator can journal it.
    r = resolve_by_combination_search(_unit("x = 2", "x = 3", base="x = 1"))
    assert not r.resolved
    assert r.skip_reason is not None
    assert "base" in r.skip_reason.lower()


def test_skip_reason_populated_on_below_floor():
    r = resolve_by_combination_search(_unit("a = 1", "b = 2"), floor=0.99)
    assert not r.resolved
    assert r.skip_reason is not None
    assert "floor" in r.skip_reason.lower()


class TestRefinedBlockSearch:
    """The S27 refined-block path (the 0017 specimen).

    When the marker sides over-include shared context, the raw interleave
    space duplicates that context in EVERY candidate (an interleave must
    include all lines of both sides) — the space cannot represent the
    oracle's weave. The refined path searches the diff3 conflict blocks
    and fills the winners into the clean-merge skeleton.
    """

    def test_overincluded_context_unions_through_skeleton(self):
        # Mini-0017: shared context + both sides add at overlapping spots.
        base = "fn a() {}\n\nfn b() {}\n"
        cur = "use x::Nullable;\n\nfn a() {}\n\nfn b() {}\n"
        rep = "use x::ValueTuple;\n\nfn a() {}\n\nfn b() {}\n"
        r = resolve_by_combination_search(_unit(cur, rep, base))
        assert r.resolved and r.mode == "refined-blocks"
        lines = r.text.splitlines()
        # The context appears ONCE (no duplication), both additions kept.
        assert lines.count("fn a() {}") == 1
        assert lines.count("fn b() {}") == 1
        assert "use x::Nullable;" in r.text
        assert "use x::ValueTuple;" in r.text

    def test_modification_conflict_still_declined(self):
        # A shared base line the sides changed: the raw path's scope guard
        # must hold through the refined path too — per BLOCK base check.
        r = resolve_by_combination_search(_unit("x = 2", "x = 3", base="x = 1"))
        assert not r.resolved
        assert r.skip_reason == "modification conflict (non-empty base)"

    def test_one_side_empty_still_declines(self):
        # diff3 would merge this cleanly — the degenerate guard must fire
        # BEFORE the refined path (regression: the clean-merge branch once
        # bypassed it).
        assert not resolve_by_combination_search(_unit("x = 1", "")).resolved
        assert not resolve_by_combination_search(_unit("", "x = 1")).resolved

    def test_clean_merge_returns_merged_text(self):
        # Sides that git merges cleanly (additions at different spots): the
        # union IS the clean merge — no marker residue, both additions kept.
        base = "a\nb\n"
        cur = "a\nA\nb\n"
        rep = "a\nb\nB\n"
        r = resolve_by_combination_search(_unit(cur, rep, base))
        assert r.resolved and r.mode == "refined-blocks"
        assert r.fitness == 1.0
        assert "A" in r.text and "B" in r.text
        assert "<<<" not in r.text and ">>>" not in r.text

    def test_use_refined_false_restores_raw_behavior(self):
        base = "fn a() {}\n\nfn b() {}\n"
        cur = "use x::Nullable;\n\nfn a() {}\n\nfn b() {}\n"
        rep = "use x::ValueTuple;\n\nfn a() {}\n\nfn b() {}\n"
        r = resolve_by_combination_search(_unit(cur, rep, base), use_refined=False)
        # Without refined metadata the raw path's base gate declines this
        # shape (the over-included marker base is non-empty) — the pre-S27
        # behavior that starved 0017 of a both-sides candidate.
        assert not r.resolved
        assert r.skip_reason == "modification conflict (non-empty base)"

    def test_block_below_floor_declines_whole_refined_attempt(self):
        # RR47-14 (RF-936): the old fixture never armed the refined
        # path — its non-empty marker base declined at the RAW scope
        # guard before a block was ever searched, and the sole assert
        # was a tautology on that decline. The armed shape: a base
        # with shared context between TWO add/add diff3 blocks (both
        # blocks carry an EMPTY base — the per-block scope guard
        # passes, the refined search RUNS); one block's best
        # interleave falls under the floor and must decline the WHOLE
        # refined attempt (never a half-refined splice), falling to
        # the raw path's own guard.
        base = "shared ctx\n"
        from capybase.sbcr import _refined_block_search
        # the control first: both blocks floor-clearing (probed
        # 0.654) — the refined path runs AND accepts, proving the
        # fixture reaches it
        r = resolve_by_combination_search(_unit(
            "def a(): return 11111\nshared ctx\ndef c(): return 3\n",
            "def b(): return 2\nshared ctx\ndef d(): return 4\n",
            base), seed=1, max_time=5.0)
        assert r.resolved and r.mode == "refined-blocks", (
            "the control must reach and accept at the refined path — "
            f"otherwise this fixture arms nothing; got {r.skip_reason}")

        # the disease: ONE below-floor block (probed best 0.589 <
        # floor 0.60) poisons the whole attempt
        cur = "def a(): return 11111\nshared ctx\nx = 1\nx = 1\nx = 1\nx = 1\n"
        rep = "def b(): return 2\nshared ctx\ny = 2\n"
        u = _unit(cur, rep, base)
        refined = _refined_block_search(
            u, floor=0.6, max_iterations=2000,
            stagnation_limit=10, max_time=5.0, seed=1)
        assert refined is None, (
            f"one below-floor block must decline the whole refined "
            f"attempt (the mode-mixing guard);\n{refined!r}")
        # and the public API never ships a half-refined splice: the
        # unit falls to the raw path, whose non-empty-base guard
        # declines it NAMED
        r2 = resolve_by_combination_search(u, seed=1, max_time=5.0)
        assert not r2.resolved
        assert r2.skip_reason == "modification conflict (non-empty base)"


def test_rr15_47_sides_stay_contiguous_in_the_union():
    """RR15-47 (rewritten per RR55-14/§12.14): the original law — a
    control header is never split from its body — is SUBSUMED by the
    deterministic union: ours' lines ride contiguously, then theirs'
    verbatim, in their original order. Nothing is ever interleaved
    BETWEEN a header and its body because nothing is interleaved at
    all (the old hill-climb probes split blocks across 10 seeds; the
    old witness computed the space on LINES where the code ran on
    BLOCKS — the stale rationale RR55-07 flagged)."""
    from capybase.sbcr import _search_blocks

    # blank-separated multi-line blocks — 8+4 blocks, interleaving
    # space C(12,8)=495 on BLOCKS... shaped so the PARENT routed it to
    # its hill branch (a blank-separated 7+7 shape, C(14,7)=3432 > the
    # old 1024 threshold; the old contiguous-shape fixture grouped into
    # 6+2 blocks, space 28 ≤ the threshold — RR55-09's lines-vs-blocks
    # observation — and the parent's exhaustive ties returned this same
    # concatenation, pinning nothing about the deleted hill)
    ours = ["int setup(void) {", "    init_a();", "}", "",
            "int run(void) {", "    step_a();", "}", "",
            "int close(void) {", "    fin_a();", "}", "",
            "int fourth(void) {", "    four_a();", "}"]
    theirs = ["    init_c();", "    step_c();", "", "    fin_c();",
              "int extra(void) {", "    ex_a();", "}", "",
              "int fifth(void) {", "    five_a();", "}"]
    for seed in range(3):
        r, score = _search_blocks(
            ours, theirs, floor=0.0, max_iterations=60,
            stagnation_limit=8, max_time=2.0)
        assert r is not None
        # the union is preserved: every line of both sides survives
        assert sorted(r) == sorted(ours + theirs)
        # and each side rides as ONE contiguous verbatim run (the
        # stronger form of the block-atomicity law)
        assert r == list(ours) + list(theirs), (seed, r)

    # the one-line-theirs control: theirs' line lands after ours' whole
    # run — never inside it
    r2, _ = _search_blocks(
        ["if (cond) {", "    do_a();", "}"], ["int standby = 1;"],
        floor=0.0, max_iterations=10, stagnation_limit=5, max_time=2.0)
    assert r2 == ["if (cond) {", "    do_a();", "}", "int standby = 1;"]


def test_rr15_47_effective_base_takes_none_metadata():
    """RR15-47 leg 1: the advisory diff3 refinement read
    structural_metadata.get() bare — an assignment-bypassed None
    crashed with AttributeError (probe pre-fix). The raw base is the
    documented fallback."""
    from types import SimpleNamespace as NS
    from capybase.conflict_model import ConflictUnit
    from capybase.sbcr import _effective_base

    u = ConflictUnit.model_construct(
        base=NS(text="raw base text", label="BASE"))
    u.structural_metadata = None            # the unvalidated mutation
    assert _effective_base(u) == "raw base text"

    # controls: refinement still wins when present; missing key falls back
    u2 = ConflictUnit.model_construct(
        base=NS(text="raw", label="BASE"),
        structural_metadata={"diff3_refined": {"base": "refined"}})
    assert _effective_base(u2) == "refined"
    u3 = ConflictUnit.model_construct(
        base=NS(text="raw", label="BASE"), structural_metadata={})
    assert _effective_base(u3) == "raw"


def test_rr16_30_skeleton_fill_misalignment_declines_not_leaks():
    """RR16-30: _fill_skeleton's fill loop only replaced a conflict
    region while fills remained — a skeleton with MORE regions than
    fills copied the excess region's raw markers (``<<<<<<<`` …
    ``>>>>>>>``) verbatim into the "resolved" text, and a skeleton
    with FEWER regions silently DROPPED the surplus fill (a
    clean-looking file missing a whole resolution). Both shapes now
    decline (None): the caller falls back to the raw path — the
    subsystem's own skip discipline — rather than splice markers or
    crash mid-loop (the blueprint's ValueError rejected: no exception
    barrier exists at the orchestrator seat)."""
    from capybase.sbcr import _fill_skeleton

    two_regions = (
        "clean1\n"
        "<<<<<<< HEAD\nours1\n=======\ntheirs1\n>>>>>>> s\n"
        "mid\n"
        "<<<<<<< HEAD\nours2\n=======\ntheirs2\n>>>>>>> s\n"
        "clean2\n")
    # the leak victim: region 2 keeps its raw markers — pre-fix the
    # returned text CONTAINED them
    assert _fill_skeleton(two_regions, ["R1"]) is None
    # the drop victim: fill R2 vanishes without a trace — pre-fix the
    # output was the clean-looking 'a\nR1\nb\n'
    assert _fill_skeleton(
        "a\n<<<<<<< H\no\n=======\nt\n>>>>>>> s\nb\n",
        ["R1", "R2"]) is None
    # the aligned control (green both sides): both regions filled
    assert _fill_skeleton(two_regions, ["R1", "R2"]) == \
        "clean1\nR1\nmid\nR2\nclean2\n"
    # ======= as CONTENT rides lawfully: every real leak retains its
    # region delimiters, so the lone separator is not a decline
    # trigger (markdown setext / RST underlines in the fills)
    assert _fill_skeleton(
        "a\n<<<<<<< H\nTitle\n=======\nOther\n>>>>>>> s\nb\n",
        ["Title\n======="]) == "a\nTitle\n=======\nb\n"


def test_rr16_28_disposition_freeze_the_deterministic_union():
    """RR16-28 DISPOSITIONED (re-frozen per RR55-14): _search_blocks
    proposes the DETERMINISTIC union — ours' lines then theirs', one
    fitness evaluation, the floor gate. The old freeze witnessed the
    block-space search (RR15-47); the search is deleted and the
    stronger law holds: each side rides as one contiguous verbatim
    run at the production floor."""
    from capybase.sbcr import _search_blocks

    ours = ["if a {", "    do_a()", "}", "if b {", "    do_b()", "}"]
    theirs = ["if c {", "    do_c()", "}"]
    res, score = _search_blocks(
        ours, theirs, floor=0.6, max_iterations=50,
        stagnation_limit=5, max_time=2.0)
    assert res is not None
    assert res == ours + theirs, res
    assert score > 0.6


def test_rr24_11_a_truncated_stream_is_never_a_clean_merge():
    """RR24-11 (fails pre-fix): a truncated diff3 stream parses to
    None, but merge_file_diff3_with_skeleton returned (None, text)
    — the SBCR consumer's `if result is None` guard missed the
    2-tuple, `not blocks` on the None read CLEAN, and the CORRUPT
    skeleton (unclosed <<<<<<< / ||||||| markers) shipped as a
    1.0-fitness clean merge into the working tree, bypassing the
    model phases with invalid syntax committed as resolved code.
    The seam now returns None-for-failure and the consumer treats
    a None blocks list as a decline, never a verdict."""
    import subprocess as _sp
    from unittest.mock import patch

    from capybase.adapters import git_diff3
    from capybase.sbcr import _refined_block_search

    truncated = ("<<<<<<< ours\nfoo\n||||||| base\nbar\n").encode(
        "utf-8", "surrogateescape")

    class _Proc:
        returncode = 1            # conflicts, from git's own contract
        stdout = truncated
        stderr = b""

    # leg 1, the seam: a truncated stream declines to None
    with patch.object(_sp, "run", return_value=_Proc()):
        r = git_diff3.merge_file_diff3_with_skeleton(
            "base\n", "ours\n", "theirs\n")
    assert r is None                     # pre-fix: (None, truncated)

    # leg 2, the consumer: an unparseable stream smuggled as a
    # (None, text) tuple declines, never a 1.0 clean merge
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=0, unit_id="u1", path="f.txt",
        original_worktree_text="x\n",
        base=ConflictSide(label="BASE", text="base\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                            text="ours\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                            text="theirs\n"),
    )
    # (the 3-tuple shape since the RR42 review pass: the run's nonce
    # labels ride along for the skeleton filler; the smuggle is the same)
    with patch.object(
            git_diff3, "merge_file_diff3_with_skeleton",
            return_value=(None, truncated.decode(
                "utf-8", "surrogateescape"), None)):
        out = _refined_block_search(
            unit, floor=0.0, max_iterations=1, stagnation_limit=1,
            max_time=1.0, seed=0)
    assert out is None                   # pre-fix: (corrupt, 1.0)
