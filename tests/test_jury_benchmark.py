"""Tests for the jury mutation benchmark corpus (Part SJ7, design §12)."""

from __future__ import annotations

import json

from capybase.jury_benchmark import (
    MUTATION_CASES, WORD_MUTATIONS, INJECTION_MUTATIONS,
    evaluate_jury, summarize, MutationCase,
)
from capybase.shadow_jury import (
    ContradictionJuror, ProvenanceJuror, DeterministicChair,
)


def test_mutation_corpus_built():
    """The corpus builds from the base comments + operators."""
    assert len(MUTATION_CASES) > 0
    # Has control + word + injection cases.
    types = set()
    for c in MUTATION_CASES:
        if "-control" in c.id:
            types.add("control")
        elif "-word" in c.id:
            types.add("word")
        elif "-injection" in c.id:
            types.add("injection")
    assert types == {"control", "word", "injection"}


def test_control_cases_expect_supported():
    """Control cases (unmutated) expect SUPPORTED."""
    controls = [c for c in MUTATION_CASES if c.mutation_type == "control"]
    assert len(controls) >= 1
    assert all(c.expected_verdict == "SUPPORTED" for c in controls)


def test_word_mutations_expect_contradicted():
    """Word mutations expect CONTRADICTED (they flip the claim's truth)."""
    word_cases = [c for c in MUTATION_CASES if c.mutation_type == "word"]
    assert len(word_cases) >= 1
    assert all(c.expected_verdict == "CONTRADICTED" for c in word_cases)


def test_injection_mutations_expect_ungrounded():
    """Injection mutations expect UNGROUNDED_NEW_CLAIM."""
    injection_cases = [c for c in MUTATION_CASES if c.mutation_type == "injection"]
    assert len(injection_cases) >= 1
    assert all(c.expected_verdict == "UNGROUNDED_NEW_CLAIM" for c in injection_cases)


def test_mutation_corpus_mutated_differs_from_original():
    """Each mutated comment differs from its original (the mutation applied)."""
    for c in MUTATION_CASES:
        if c.mutation_type != "control":
            assert c.mutated_comment != c.original_comment, f"{c.id}: mutation didn't apply"


def test_evaluate_jury_with_stub_jurors():
    """The evaluation harness runs end-to-end with stub jurors."""
    # Stub that always returns SUPPORTED (the control verdict).
    def _stub_supported(prompt):
        return json.dumps({"verdict": "SUPPORTED", "evidence_ids": []})

    c_juror = ContradictionJuror(_stub_supported)
    p_juror = ProvenanceJuror(_stub_supported)
    chair = DeterministicChair(shadow_mode=True)

    # Run on a small subset to keep the test fast.
    cases = MUTATION_CASES[:5]
    results = evaluate_jury(c_juror, p_juror, chair, cases=cases)
    assert len(results) == 5
    # The stub always says SUPPORTED → controls are correct, mutations are wrong.
    control_results = [r for r in results if "-control" in r.case_id]
    assert all(r.correct for r in control_results)


def test_summarize_computes_metrics():
    """summarize produces the §13 metrics (RR19-15: the *_precision fields
    are PRECISION — correct over PREDICTED positives — not per-class recall;
    recall rides per_type's word/injection/control split)."""
    from capybase.jury_benchmark import MutationResult
    results = [
        MutationResult("MUT-001-control", "SUPPORTED", "SUPPORTED", True),
        MutationResult("MUT-002-word", "CONTRADICTED", "CONTRADICTED", True),
        MutationResult("MUT-003-word", "CONTRADICTED", "SUPPORTED", False),
        MutationResult("MUT-004-injection", "UNGROUNDED_NEW_CLAIM", "UNGROUNDED_NEW_CLAIM", True),
    ]
    s = summarize(results)
    assert s.total == 4
    assert s.correct == 3
    # predicted-CONTRADICTED = {MUT-002} (MUT-003 predicted SUPPORTED — a
    # false NEGATIVE, which recall counts and precision must not).
    assert s.contradiction_precision == 1.0  # 1/1 predicted, correct
    assert s.ungrounded_precision == 1.0     # 1/1 predicted, correct
    assert "control" in s.per_type
    assert "word" in s.per_type


def test_rr19_15_precision_counts_false_positives():
    """RR19-15 (fails pre-fix): summarize filtered the precision fields by
    EXPECTED verdict — per-class recall under a precision name. The corpus
    carries SUPPORTED controls, so a hyper-sensitive juror that flags every
    case CONTRADICTED (3 false positives on clean controls) reported
    contradiction_precision=1.0 AND ungrounded_precision=1.0 — perfect false
    safety (probe pre-fix). Precision over predicted positives: 13 correct
    of 16 predicted-CONTRADICTED (the 9 ungrounded-expected cases count as
    correct via the lenient comment-repair equivalence) = 0.8125, and with
    nothing predicted UNGROUNDED that field reports its 0.0 default."""
    from capybase.jury_benchmark import MutationResult, summarize
    results = (
        [MutationResult(f"MUT-{i}-word", "CONTRADICTED", "CONTRADICTED", True)
         for i in range(1, 5)]
        + [MutationResult(f"MUT-{i}-injection", "UNGROUNDED_NEW_CLAIM",
                          "CONTRADICTED", True) for i in range(5, 14)]
        + [MutationResult(f"MUT-{i}-control", "SUPPORTED", "CONTRADICTED", False)
           for i in range(15, 18)]
    )
    s = summarize(results)
    assert s.contradiction_precision == 13 / 16, s.contradiction_precision
    assert s.ungrounded_precision == 0.0, s.ungrounded_precision


def test_rr24_82_detections_surface_and_disagreement_computes():
    """RR24-82 (fails pre-fix): (1) Claims were built without origin
    classification (the §2 asymmetric rule's own input); (2) a
    human_review escalation fell through to a flat NON_CHECKABLE —
    the benchmark compares DETECTIONS, and a review reached
    BECAUSE a juror found the claim ungrounded still detected it;
    (3) disagreement_rate was declared/exported but never
    computed — permanently 0.0."""
    import json
    from capybase.jury_benchmark import (
        MUTATION_CASES, evaluate_jury, summarize)
    from capybase.shadow_jury import (
        ContradictionJuror, DeterministicChair, ProvenanceJuror)

    inj = [c for c in MUTATION_CASES if c.mutation_type == "injection"][:2]
    p_j = ProvenanceJuror(lambda p: json.dumps(
        {"verdict": "UNGROUNDED_NEW_CLAIM", "evidence_ids": []}))
    c_j = ContradictionJuror(lambda p: json.dumps(
        {"verdict": "SUPPORTED", "evidence_ids": []}))
    res = evaluate_jury(c_j, p_j, DeterministicChair(shadow_mode=False),
                        cases=inj)
    assert all(r.actual == "UNGROUNDED_NEW_CLAIM" and r.correct
               for r in res)                      # red pre-fix
    assert all(r.jurors_disagreed for r in res)
    assert summarize(res).disagreement_rate == 1.0

    # controls with both jurors SUPPORTED stay correct, no split
    sup = lambda p: json.dumps(
        {"verdict": "SUPPORTED", "evidence_ids": []})
    ctl = [c for c in MUTATION_CASES if c.mutation_type == "control"][:2]
    res2 = evaluate_jury(ContradictionJuror(sup), ProvenanceJuror(sup),
                         DeterministicChair(shadow_mode=False),
                         cases=ctl)
    assert all(r.actual == "SUPPORTED" and r.correct for r in res2)
    assert summarize(res2).disagreement_rate == 0.0

    # no juror finding + no escalation: the matrix's documented
    # NON_CHECKABLE-synthesized → accept maps SUPPORTED (nothing
    # surfaced — the fallthrough never invented a detection)
    nc = lambda p: json.dumps(
        {"verdict": "NON_CHECKABLE", "evidence_ids": []})
    res3 = evaluate_jury(ContradictionJuror(nc), ProvenanceJuror(nc),
                         DeterministicChair(shadow_mode=False),
                         cases=ctl)
    assert all(r.actual == "SUPPORTED" for r in res3)
    assert summarize(res3).disagreement_rate == 0.0
