"""Tests for SBCR: Search-Based Combination Resolution.

SBCR is a *candidate generator*, not a decider. It searches order-preserving
interleavings of a conflict's two sides for the highest-fitness combination
(mean similarity to both parents). Its output is ALWAYS validated by the
orchestrator before acceptance — so these unit tests pin the generator's
behavior, and the orchestrator integration test (test_sbcr_orchestrator.py)
proves the validation gate is the real safety mechanism.

Key contract points tested:
1. Both-sides-add → recovers the union (the canonical combination case).
2. One side empty → declines (degenerate; structural resolver handles it).
3. Contradictory single-line conflict → PROPOSES a concatenation (which
   validation will reject downstream) — documenting that SBCR proposes and
   validation disposes.
4. Exhaustive search is optimal for small blocks; hill climbing handles large.
5. Fitness is symmetric and bounded.
"""

from __future__ import annotations

import pytest

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.sbcr import (
    EXHAUSTIVE_THRESHOLD,
    CombinationResolution,
    _interleaving_count,
    _interleavings,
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


# ---------------------------------------------------------------------------
# Search space
# ---------------------------------------------------------------------------


def test_interleaving_count_matches_binomial():
    # C(m+n, m)
    assert _interleaving_count(2, 2) == 6
    assert _interleaving_count(3, 3) == 20
    assert _interleaving_count(0, 5) == 1
    assert _interleaving_count(5, 0) == 1
    assert _interleaving_count(0, 0) == 1


def test_interleavings_are_order_preserving():
    ours = ["o1", "o2"]
    theirs = ["t1"]
    results = list(_interleavings(ours, theirs))
    assert len(results) == _interleaving_count(2, 1) == 3
    # In every interleaving, o1 comes before o2.
    for cand in results:
        assert cand.index("o1") < cand.index("o2")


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
# Exhaustive vs hill climbing
# ---------------------------------------------------------------------------


def test_small_block_uses_exhaustive_optimal(monkeypatch):
    # 3+3 = 20 interleavings < threshold → exhaustive, so the result is the
    # globally optimal interleaving, not a local optimum.
    # RR47-25: the STRATEGY is witnessed now (the old asserts never
    # named which search ran — a routing regression to hill-climbing
    # passed).
    import capybase.sbcr as _S
    calls = {"exhaustive": 0, "hill": 0}
    _ex, _hc = _S._exhaustive_best, _S._hill_climb_best

    def _spy_ex(*a, **k):
        calls["exhaustive"] += 1
        return _ex(*a, **k)

    def _spy_hc(*a, **k):
        calls["hill"] += 1
        return _hc(*a, **k)
    monkeypatch.setattr(_S, "_exhaustive_best", _spy_ex)
    monkeypatch.setattr(_S, "_hill_climb_best", _spy_hc)
    r = resolve_by_combination_search(_unit("o1\no2\no3", "t1\nt2\nt3"))
    assert r.resolved
    assert len(r.text.splitlines()) == 6
    assert calls["exhaustive"] >= 1 and calls["hill"] == 0, calls


def test_large_block_uses_hill_climbing_and_returns_union(monkeypatch):
    # 8+8 = 12870 interleavings > threshold → hill climbing. It should still
    # find a full combination (all 16 lines) given a fixed seed.
    # RR47-25: blank-line separated lines (ONE BLOCK EACH) — the
    # contiguous fixture was a single block per side (space 2,
    # EXHAUSTIVE, probed by spy: the old test never witnessed hill
    # climbing at all).
    ours = "\n\n".join(f"o{i}" for i in range(8))
    theirs = "\n\n".join(f"t{i}" for i in range(8))
    # RR47-25: the strategy witnessed — hill climbing engaged,
    # exhaustive declined by the threshold
    import capybase.sbcr as _S
    calls = {"exhaustive": 0, "hill": 0}
    _ex, _hc = _S._exhaustive_best, _S._hill_climb_best
    monkeypatch.setattr(
        _S, "_exhaustive_best",
        lambda *a, **k: calls.__setitem__("exhaustive",
                                          calls["exhaustive"] + 1)
        or _ex(*a, **k))
    monkeypatch.setattr(
        _S, "_hill_climb_best",
        lambda *a, **k: calls.__setitem__("hill", calls["hill"] + 1)
        or _hc(*a, **k))
    r = resolve_by_combination_search(_unit(ours, theirs), seed=12345)
    assert r.resolved
    # full union, counting CONTENT lines (the blank separators ride)
    assert len([l for l in r.text.splitlines() if l.strip()]) == 16
    assert r.fitness > 0.6
    # RR48-14: both directions — hill engaged AND exhaustive declined
    # by the threshold (a both-strategies routing regression passed
    # the one-sided hill >= 1)
    assert calls["hill"] >= 1 and calls["exhaustive"] == 0, calls


def test_hill_climbing_is_reproducible_with_seed():
    ours = "\n".join(f"o{i}" for i in range(8))
    theirs = "\n".join(f"t{i}" for i in range(8))
    r1 = resolve_by_combination_search(_unit(ours, theirs), seed=7)
    r2 = resolve_by_combination_search(_unit(ours, theirs), seed=7)
    assert r1.text == r2.text
    assert r1.fitness == r2.fitness


# ---------------------------------------------------------------------------
# Stagnation early-exit
# ---------------------------------------------------------------------------


def test_stagnation_limit_still_finds_union_on_balanced_block():
    """A reasonable stagnation limit must not hurt result quality on a balanced
    large block — the search converges well before the limit. The full 16-line
    union should still be found."""
    ours = "\n".join(f"o{i}" for i in range(8))
    theirs = "\n".join(f"t{i}" for i in range(8))
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=12345, stagnation_limit=64
    )
    assert r.resolved
    assert len(r.text.splitlines()) == 16  # full union, no quality loss


def test_stagnation_default_is_reproducible():
    """The default stagnation limit is deterministic given a seed — same result
    across runs (the early-exit is a function of fitness, which is deterministic,
    and the seeded RNG)."""
    ours = "\n".join(f"o{i}" for i in range(10))
    theirs = "\n".join(f"t{i}" for i in range(10))
    r1 = resolve_by_combination_search(_unit(ours, theirs), seed=99)
    r2 = resolve_by_combination_search(_unit(ours, theirs), seed=99)
    assert r1.text == r2.text
    assert r1.fitness == r2.fitness


def test_stagnation_bounded_by_max_iterations_too(monkeypatch):
    """Even with a generous stagnation limit, max_iterations is still a hard
    ceiling. A tiny budget returns a result (or declines) without hanging.
    RR49-01: the RR48-14 monotonicity witness was VACUOUS — the
    contiguous 8+8 fixture is ONE block per side (interleaving space
    2 ≤ EXHAUSTIVE_THRESHOLD), so both drives took the EXHAUSTIVE
    branch, which never reads max_iterations (probed: {hill: 0,
    exhaustive: 2}, fit_wide == fit_tiny identically). The
    blank-line-separated fixture reaches the HILL branch (7+7 blocks,
    space C(14,7) = 3432 > 1024) where the budget binds, with a
    fitness-evaluation spy keyed to it."""
    ours = "\n".join(f"o{i}" for i in range(8))
    theirs = "\n".join(f"t{i}" for i in range(8))
    # max_iterations=1 → at most one evaluation; must return promptly.
    # the HILL-branch fixture: blank lines split each side into 7
    # blocks of 2 lines (the interleaving space exceeds the exhaustive
    # threshold, so _search_blocks takes the budget-reading branch)
    hill_ours = "\n\n".join(f"o{i}a()\no{i}b();" for i in range(7))
    hill_theirs = "\n\n".join(f"t{i}a()\nt{i}b();" for i in range(7))
    from capybase import sbcr as _sb
    import random as _rand
    calls = {"n": 0}
    _real_fitness = _sb.fitness

    def _counting_fitness(cand, o, t):
        calls["n"] += 1
        return _real_fitness(cand, o, t)

    monkeypatch.setattr(_sb, "fitness", _counting_fitness)
    _, fit_tiny = _sb._search_blocks(
        hill_ours.splitlines(), hill_theirs.splitlines(), floor=0.0,
        max_iterations=1, stagnation_limit=10000, max_time=3.0,
        rng=_rand.Random(1))
    # the ceiling BINDS: one budget unit = exactly one fitness eval
    # (the outer loop consumes the first eval, the inner climb's
    # `iters < max_iterations` gate refuses to open)
    assert calls["n"] == 1, calls["n"]
    calls["n"] = 0
    _, fit_wide = _sb._search_blocks(
        hill_ours.splitlines(), hill_theirs.splitlines(), floor=0.0,
        max_iterations=500, stagnation_limit=10000, max_time=0.3,
        rng=_rand.Random(1))
    # the wide budget searched far more of the same space (a ceiling
    # regression makes these counts equal) ...
    assert calls["n"] > 1, calls["n"]
    # ... and on the SHARED seed the wide run's first eval is the
    # tiny run's eval, so its best is at least the tiny one's
    assert fit_wide >= fit_tiny, (fit_tiny, fit_wide)
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=1, max_iterations=1, stagnation_limit=10000
    )
    # Resolved or not, the call must terminate and return a well-formed result.
    assert isinstance(r.fitness, float)


def test_stagnation_limit_is_tunable():
    """The parameter threads through to the hill-climb search. A very tight
    limit on a large block still yields a valid (non-crashing) result — the
    early-exit never leaves the resolver in a bad state."""
    ours = "\n".join(f"o{i}" for i in range(12))
    theirs = "\n".join(f"t{i}" for i in range(12))
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=42, stagnation_limit=4
    )
    # With such a tight limit it may resolve or decline; either is acceptable as
    # long as it terminates cleanly and reports an honest fitness.
    assert isinstance(r.fitness, float)
    if r.resolved:
        assert r.text  # non-empty resolved text
    # RR47-25: the BUDGET law (the old smoke had no bound check) —
    # budget monotonicity: a generous limit's best-found fitness is
    # never WORSE than the tight limit's on the same seed
    from capybase.sbcr import _search_blocks
    import random as _rand
    _ours = [f"o{i}" for i in range(12)]
    _theirs = [f"t{i}" for i in range(12)]
    _, fit_tight = _search_blocks(
        _ours, _theirs, floor=0.0, max_iterations=500,
        stagnation_limit=4, max_time=3.0, rng=_rand.Random(42))
    _, fit_wide = _search_blocks(
        _ours, _theirs, floor=0.0, max_iterations=500,
        stagnation_limit=100, max_time=3.0, rng=_rand.Random(42))
    assert fit_wide >= fit_tight, (fit_tight, fit_wide)


def test_exhaustive_threshold_is_sane():
    # The threshold should keep exhaustive cost bounded (~1k candidates) while
    # being large enough to cover typical conflict blocks without hill climbing.
    assert 256 <= EXHAUSTIVE_THRESHOLD <= 4096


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


def test_hill_climb_never_drops_a_side_union():
    # The union-constrained search must keep EVERY line from both sides in the
    # result — char-level fitness would otherwise prefer a truncated candidate
    # (length bias). This is the core fix for the §4.3 truncation failure mode.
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
    # The search space is order-preserving interleavings of ALL lines from
    # both sides (full union, not subsets). The shrinkage guard that was here
    # before could never fire because every candidate contains all lines.
    # This test verifies the search correctly returns a candidate that
    # includes ALL lines from both sides.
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
    # A tiny time budget must stop the hill-climb promptly without hanging,
    # regardless of how large the search space is. The result is well-formed.
    ours = "\n".join(f"o{i}" for i in range(20))
    theirs = "\n".join(f"t{i}" for i in range(20))
    import time as _time
    t0 = _time.monotonic()
    r = resolve_by_combination_search(
        _unit(ours, theirs), seed=1, max_time=0.05, max_iterations=10**9,
    )
    elapsed = _time.monotonic() - t0
    assert elapsed < 2.0  # the 0.05s budget bounds it well under this
    assert isinstance(r.fitness, float)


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


def test_rr15_47_blocks_are_atomic_in_the_interleaving():
    """RR15-47: _search_blocks grouped lines into blocks and immediately
    FLATTENED them back — the search interleaved raw lines, exploding
    the space from C(blocks) to C(lines) and letting hill-climb settle
    at local optima that splice single lines between a control header
    and its body (probe pre-fix, seed 1: init_c() inserted right after
    the setup() header, splitting the block). Blocks are the search's
    unit now; the winner flattens back to lines."""
    import random
    from capybase.sbcr import _group_into_blocks, _search_blocks

    def splits(result, ours, theirs):
        # a block is intact iff its exact tuple appears as a CONTIGUOUS
        # window of the result (first-line anchoring misfires on
        # repeated openers/closers like '}')
        seq = tuple(result)
        for b in list(_group_into_blocks(ours)) + \
                list(_group_into_blocks(theirs)):
            blk = tuple(b)
            n = len(blk)
            if not any(seq[i:i + n] == blk
                       for i in range(len(seq) - n + 1)):
                return True
        return False

    # 18 lines -> C(18,12)=18564 interleavings > EXHAUSTIVE_THRESHOLD,
    # so _search_blocks rides the HILL path (pre-fix: all 10 probed
    # seeds split a block; the small 10-line shapes take exhaustive,
    # whose optimum happened to be block-legal)
    ours = ["int setup(void) {", "    init_a();", "    init_b();", "}",
            "int run(void) {", "    step_a();", "    step_b();", "}",
            "int close(void) {", "    fin_a();", "    fin_b();", "}"]
    theirs = ["    init_c();", "    step_c();", "    fin_c();",
              "int extra(void) {", "    ex_a();", "}"]
    for seed in range(10):
        r, score = _search_blocks(
            ours, theirs, floor=0.0, max_iterations=60,
            stagnation_limit=8, max_time=2.0, rng=random.Random(seed))
        assert r is not None
        assert not splits(r, ours, theirs), (seed, r)
        # the union is preserved: every line of both sides survives
        assert sorted(r) == sorted(ours + theirs)

    # the exhaustive path is block-atomic too: a one-line theirs may
    # land before or after a block, never inside it
    r2, _ = _search_blocks(
        ["if (cond) {", "    do_a();", "}"], ["int standby = 1;"],
        floor=0.0, max_iterations=10, stagnation_limit=5, max_time=2.0,
        rng=random.Random(0))
    assert r2.index("int standby = 1;") in (0, r2.index("}") + 1)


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


def test_rr16_28_disposition_freeze_the_block_search_is_real():
    """RR16-28 DISPOSITIONED ALREADY-FIXED (= RR15-47, 24e6580):
    _search_blocks runs over BLOCKS — space computed on block counts,
    the search's unit is the block, flattening only at the end. The
    live probe: the RR15-47 docstring names this exact repair; this
    freeze states it under RR16-28's ID for the round's sweep."""
    from capybase.sbcr import _search_blocks, _group_into_blocks

    ours = ["if a {", "    do_a()", "}", "if b {", "    do_b()", "}"]
    theirs = ["if c {", "    do_c()", "}"]
    # RR47-25: the production floor — at floor=0.0 the search accepts
    # junk winners (the freeze's old floor), and the old assert was
    # bare MEMBERSHIP (trivially true under the union law). The
    # RR15-47 splits() witness, canonical blocks, at this seat now.
    res, score = _search_blocks(
        ours, theirs, floor=0.6, max_iterations=50,
        stagnation_limit=5, max_time=2.0, rng=__import__("random").Random(7))
    assert res is not None

    def _splits(result, ours_, theirs_):
        seq = tuple(result)
        for b in list(_group_into_blocks(ours_)) + \
                list(_group_into_blocks(theirs_)):
            blk = tuple(b)
            if blk not in _windows(seq, len(blk)):
                return True
        return False

    def _windows(seq, n):
        return {seq[i:i + n] for i in range(len(seq) - n + 1)}

    assert not _splits(res, ours, theirs), res


def test_rr18_30_stagnation_counts_restarts_not_neighbors(monkeypatch):
    """RR18-30 (fails pre-fix): stagnation incremented per
    non-improving NEIGHBOR, so a first-improvement climb whose
    next move sat deeper than the limit aborted the ENTIRE search
    — probe pre-fix: 11 of 200 fitness evaluations consumed, zero
    random restarts, 94% of the budget wasted. Post-fix
    stagnation advances once per restart that peaks without
    improving the global best."""
    import capybase.sbcr as S
    calls = {"n": 0}
    real = S.fitness

    def counting(cand, ours, theirs):
        calls["n"] += 1
        return real(cand, ours, theirs)

    monkeypatch.setattr(S, "fitness", counting)
    ours = [f"def o{i}(): pass" for i in range(12)]
    theirs = [f"def t{i}(): pass" for i in range(12)]
    best, fit = S._hill_climb_best(
        ours, theirs, floor=0.0, max_iterations=200,
        rng=__import__("random").Random(7), max_time=10.0)
    # the budget is actually spent on climbing + restarts (pre-fix
    # this exact scenario consumed 11 evaluations)
    assert calls["n"] >= 40, calls["n"]
    assert calls["n"] <= 200
    assert best is not None and fit > 0.0
    # and a climb still terminates: the plateau exit fires after
    # stagnation_limit restarts fail to improve the global best
    calls["n"] = 0
    out = S._hill_climb_best(
        ours, theirs, floor=0.0, max_iterations=1000,
        rng=__import__("random").Random(7), max_time=10.0,
        stagnation_limit=3)
    assert out[1] > 0.0  # terminates, returns honest fitness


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
