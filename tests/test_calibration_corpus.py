"""Tests for the blessed calibration corpus.

Two invariants: (1) every conflict is a well-formed ConflictUnit that the
resolve prompt builder accepts; (2) every ``expected_text`` is genuinely
ACHIEVABLE — a candidate whose resolved_text equals it scores as correct under
the quality scorer. This guards against authoring an unresolvable corpus (the
failing property of the old x=1/2/3 probe).
"""

from __future__ import annotations

import pytest

from capybase.calibration_corpus import (
    CALIBRATION_CONFLICTS,
    conflicts_with_context,
)
from capybase.conflict_model import ConflictUnit, ContextBundle
from capybase.resolution_engine import build_resolve_prompt


def test_corpus_has_expected_shape():
    assert len(CALIBRATION_CONFLICTS) >= 15
    titles = [c.title for c in CALIBRATION_CONFLICTS]
    # Breadth across conflict shapes (the original five + the expanded coverage).
    for t in (
        "list-combine", "dict-combine", "both-sides-add", "indent-sensitive",
        "text-combine",
        "rust-struct-fields", "rust-impl-methods",  # Rust syntax
        "multi-hunk", "import-combine", "distinct-functions",  # structural tension
        "same-line-pick",  # semantically-incompatible (must pick one)
        "modify-delete-keeper-wins",  # modify/delete shape
        "long-block-combine",  # long-context reproduction
        "rename-plus-add",  # rename + independent addition
    ):
        assert t in titles, f"missing corpus shape: {t}"


def test_corpus_covers_both_languages():
    """Python and Rust are both first-class; the corpus must exercise both."""
    langs = {c.unit.language for c in CALIBRATION_CONFLICTS}
    assert "python" in langs
    assert "rust" in langs


def test_corpus_at_or_above_mechanism_selection_floor():
    """The corpus must be large enough for probe_two_phase to A/B-select
    (below the floor it refuses and leaves mechanisms off)."""
    from capybase.probes import _MIN_CORPUS_FOR_MECHANISM_SELECTION

    assert len(CALIBRATION_CONFLICTS) >= _MIN_CORPUS_FOR_MECHANISM_SELECTION


@pytest.mark.parametrize("conflict", CALIBRATION_CONFLICTS)
def test_each_conflict_is_well_formed(conflict):
    unit = conflict.unit
    assert isinstance(unit, ConflictUnit)
    # base must be non-empty (a real three-way conflict has shared ancestry).
    # A side may be empty ONLY for a modify/delete shape (one side deleted the
    # block); both sides empty would be degenerate.
    assert unit.base.text
    assert unit.current.text or unit.replayed.text
    # The two sides must actually diverge from base (else no conflict). For a
    # modify/delete the empty side trivially diverges; the keeper must too.
    assert unit.current.text != unit.base.text
    assert unit.replayed.text != unit.base.text
    assert conflict.expected_text  # non-empty blessed merge


@pytest.mark.parametrize("conflict", CALIBRATION_CONFLICTS)
def test_each_conflict_builds_a_resolve_prompt(conflict):
    # The real resolve prompt builder must accept it without raising.
    prompt = build_resolve_prompt(conflict.unit, ContextBundle(primary_text=""))
    assert "resolved_text" in prompt  # JSON contract present
    assert len(prompt) > 50


@pytest.mark.parametrize("conflict", CALIBRATION_CONFLICTS)
def test_expected_text_is_achievable(conflict):
    """The blessed merge must score as CORRECT when a candidate emits it.
    Guards against authoring an unresolvable corpus."""
    from capybase.conflict_model import CandidateResolution
    from capybase.quality import score_candidate

    cand = CandidateResolution(
        candidate_id="t", unit_id=conflict.unit.unit_id,
        model_name="test", prompt_version="resolve_text_block.v5",
        resolved_text=conflict.expected_text,
    )
    score = score_candidate(cand, conflict)
    assert score.correct, (
        f"blessed text for {conflict.title!r} did not score correct: "
        f"{score.detail}"
    )


def test_conflicts_with_context_pairs_resolve_prompt_ready():
    pairs = conflicts_with_context()
    assert len(pairs) == len(CALIBRATION_CONFLICTS)
    for conflict, context in pairs:
        assert isinstance(context, ContextBundle)
        # Resolving under the real engine needs a buildable prompt.
        build_resolve_prompt(conflict.unit, context)


def test_rr19_35_empty_task_fails_loudly():
    """RR19-35 leg 2 (fails pre-fix): the s27-82 loud-fail guard tested
    `task_type and ...` — the empty string (an empty --task CLI arg, an
    unset env var's '' default) waved past validation into
    ALL_CONFLICTS_BY_TASK.get('', CALIBRATION_CONFLICTS) — the SILENT
    default-corpus fallback the guard's own comment forbids. '' is the
    same typo class; it now raises. Controls: None still reads the
    active/default corpus (backward compat), and a valid task filters."""
    import pytest
    from capybase.calibration_corpus import conflicts_with_context
    with pytest.raises(ValueError, match="unknown calibration task ''"):
        conflicts_with_context(task_type="")
    # None -> the default corpus (backward-compatible)
    assert conflicts_with_context(task_type=None)
    # a valid task filters to its family
    from capybase.calibration_corpus import ALL_CONFLICTS_BY_TASK
    any_task = sorted(ALL_CONFLICTS_BY_TASK)[0]
    assert conflicts_with_context(task_type=any_task)


def test_rr26_16_setter_refuses_on_its_own_line_and_units_ride_as_copies():
    """RR26-16 (fails pre-fix on BOTH legs): (A) set_active_task_type
    assigned ANY value silently — an invalid name poisoned every later
    un-parameterized conflicts_with_context() with a ValueError far
    from the assignment that caused it; the setter now validates
    (stripped) on its own line. (B) the pairs handed out the module-
    level units BY REFERENCE — one in-place rewrite during a
    speculative resolve polluted the static benchmark for the rest of
    the process; every unit now rides as a deepcopy."""
    import pytest
    from capybase.calibration_corpus import (
        ALL_CONFLICTS_BY_TASK, set_active_task_type, conflicts_with_context,
    )

    # Leg A: the setter refuses on its own line (pre-fix: accepted,
    # and the NEXT conflicts_with_context() crashed)
    with pytest.raises(ValueError, match="unknown calibration task"):
        set_active_task_type("invalid_task_name")
    # the process is NOT poisoned after the refusal
    assert conflicts_with_context()
    # whitespace rides through; the stripped name still filters
    set_active_task_type("  test_port  ")
    try:
        assert len(conflicts_with_context()) == len(
            conflicts_with_context("test_port"))
    finally:
        set_active_task_type(None)

    # Leg B: mutating a handed-out unit cannot touch the corpus
    res = conflicts_with_context("test_port")
    res[0][0].unit.original_worktree_text = "MUTATED_CORPUS_TEXT"
    again = conflicts_with_context("test_port")
    assert again[0][0].unit.original_worktree_text != "MUTATED_CORPUS_TEXT"
    # value semantics survive: the copies equal their corpus entries
    corpus = ALL_CONFLICTS_BY_TASK["test_port"]
    assert again[0][0] == corpus[0]
