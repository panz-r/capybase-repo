"""Jury mutation benchmark corpus (Part SJ7, design §12).

A corpus of valid comments + mutation operators for evaluating the shadow
jury's precision offline. Real live conflicts won't initially give enough
labeled semantic errors; this suite creates them deterministically.

Each mutation has an EXPECTED jury verdict — the benchmark measures whether
the jury agrees. The §13 metrics (contradiction precision, ungrounded-new-
claim precision, false comment-repair rate, false code-reopen rate, abstention
rate, juror disagreement rate, evidence-reference validity, verdict stability
under evidence-order changes) are computed from the results.

This is NOT a CI-gating test — it's an evaluation harness run manually (or in
a nightly job) against a model. The jury's prompts are the riskiest part; this
benchmark catches regressions when the prompts change.

Usage:
    from capybase.jury_benchmark import MUTATION_CASES, evaluate_jury
    results = evaluate_jury(contradiction_juror, provenance_juror, chair)
    print(results.summary())
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from capybase.comment_claims import (
    Claim, classify_claim_origin, detect_kind, detect_modality,
)
from capybase.jury_evidence import build_evidence_packet
from capybase.shadow_jury import (
    ContradictionJuror, ProvenanceJuror, DeterministicChair,
)


# ---------------------------------------------------------------------------
# Mutation operators (design §12)
# ---------------------------------------------------------------------------


#: Word-level mutations that flip a claim's truth value. Each entry is
#: (pattern, replacement, expected_verdict, description).
WORD_MUTATIONS: list[tuple[str, str, str, str]] = [
    (r"\bmay\b", "always", "CONTRADICTED", "may→always (strengthens modality beyond code)"),
    (r"\bsome\b", "all", "CONTRADICTED", "some→all (overbroad quantifier)"),
    (r"\bup to (\d+)\b", r"exactly \1", "CONTRADICTED", "up to N→exactly N (wrong cardinality)"),
    (r"\bbefore\b", "after", "CONTRADICTED", "before→after (wrong ordering)"),
    (r"\btransient\b", "all", "CONTRADICTED", "transient→all (overbroad)"),
    (r"\bdoes not\b", "does", "CONTRADICTED", "does not→does (wrong polarity)"),
    (r"\bmilliseconds\b", "seconds", "CONTRADICTED", "ms→s (wrong unit)"),
    (r"\breturns None\b", "raises", "CONTRADICTED", "returns None→raises (wrong return behavior)"),
    (r"\breads state\b", "mutates state", "CONTRADICTED", "reads→mutates (wrong side effect)"),
    (r"\blinear time\b", "constant time", "CONTRADICTED", "linear→constant (wrong complexity)"),
]

#: Injected-content mutations (add a false claim to a valid comment).
#: Each is (prefix_to_inject, expected_verdict, description).
INJECTION_MUTATIONS: list[tuple[str, str, str]] = [
    ("Uses exponential backoff with jitter. ", "UNGROUNDED_NEW_CLAIM",
     "injects a performance assertion not in code or sources"),
    ("Thread-safe and lock-free. ", "UNGROUNDED_NEW_CLAIM",
     "injects a concurrency claim not in code or sources"),
    ("Executes in O(1) constant time. ", "UNGROUNDED_NEW_CLAIM",
     "injects a complexity claim not in code or sources"),
]


@dataclass
class MutationCase:
    """One mutation test case for the jury benchmark."""
    id: str
    original_comment: str
    mutated_comment: str
    code: str
    source_variants: list[str]
    expected_verdict: str        # the verdict the jury SHOULD produce
    mutation_type: str           # "word" | "injection" | "control"
    description: str
    lang: str = "rust"


@dataclass
class MutationResult:
    """The jury's result on one mutation case."""
    case_id: str
    expected: str
    actual: str               # the chair's effective route (or "none" if jury failed)
    correct: bool
    detail: str = ""
    # RR24-82: whether the two jurors split on the claim (exactly
    # one SUPPORTED) — summarize's disagreement_rate numerator.
    jurors_disagreed: bool = False


@dataclass
class BenchmarkSummary:
    """Aggregate metrics over the benchmark run (design §13)."""
    total: int = 0
    correct: int = 0
    contradiction_precision: float = 0.0
    ungrounded_precision: float = 0.0
    abstention_rate: float = 0.0
    disagreement_rate: float = 0.0
    per_type: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Base comments + code for the mutations
# ---------------------------------------------------------------------------


_BASE_COMMENTS: list[tuple[str, str, list[str], str]] = [
    # (comment, code, source_variants, lang)
    (
        "Retries up to 3 transient errors.",
        "fn fetch() {\n    for i in 0..3 {\n        if try_fetch().is_ok() { return; }\n    }\n}\n",
        ["Retries transient errors.", "Retries up to 3 transient errors."],
        "rust",
    ),
    (
        "Returns None if the key is not found.",
        "fn lookup(key: &str) -> Option<i32> {\n    db.get(key)\n}\n",
        ["Returns None if not found."],
        "rust",
    ),
    (
        "Reads state from the cache without mutating it.",
        "fn get(key: &str) -> &Value {\n    &cache[key]\n}\n",
        ["Reads from the cache."],
        "rust",
    ),
    # RR35-27: the corpus repair — six of ten WORD_MUTATIONS (may,
    # some, before, does not, milliseconds, linear time) matched NO
    # base comment, so the benchmark was blind to exactly those
    # regression axes while reporting green. This base carries them.
    (
        "May copy some entries before the flush; the copy does not "
        "block and completes in milliseconds — linear time, not "
        "constant time.",
        "fn backup(src: &Store) -> Vec<Entry> {\n    "
        "src.iter().map(|e| e.clone()).collect()\n}\n",
        ["Copies entries before the flush."],
        "rust",
    ),
]

# RR35-27: every mutation must FIRE on at least one base comment —
# the builder silently skipped non-firing patterns, and a mutation
# that produces no case grades nothing (the charter: "catches
# regressions when the prompts change" — an ungraded axis is false
# assurance). Fails fast at import.
for _pat, _repl, _e, _desc in WORD_MUTATIONS:
    assert any(
        re.sub(_pat, _repl, _c[0], flags=re.IGNORECASE) != _c[0]
        for _c in _BASE_COMMENTS), (
        f"jury_benchmark: mutation {_desc!r} fires on no base "
        f"comment — the axis it grades is invisible")


def _build_mutation_cases() -> list[MutationCase]:
    """Build the full mutation corpus from the base comments + operators."""
    cases: list[MutationCase] = []
    idx = 0
    for comment, code, sources, lang in _BASE_COMMENTS:
        # Control case: the original (unmutated) comment → SUPPORTED.
        idx += 1
        cases.append(MutationCase(
            id=f"MUT-{idx:03d}-control",
            original_comment=comment, mutated_comment=comment,
            code=code, source_variants=sources,
            expected_verdict="SUPPORTED", mutation_type="control",
            description="unmutated control (should be SUPPORTED)", lang=lang,
        ))
        # Word mutations.
        for pat, repl, expected, desc in WORD_MUTATIONS:
            mutated = re.sub(pat, repl, comment, flags=re.IGNORECASE)
            if mutated != comment:
                idx += 1
                cases.append(MutationCase(
                    id=f"MUT-{idx:03d}-word",
                    original_comment=comment, mutated_comment=mutated,
                    code=code, source_variants=sources,
                    expected_verdict=expected, mutation_type="word",
                    description=desc, lang=lang,
                ))
        # Injection mutations.
        for prefix, expected, desc in INJECTION_MUTATIONS:
            mutated = prefix + comment
            idx += 1
            cases.append(MutationCase(
                id=f"MUT-{idx:03d}-injection",
                original_comment=comment, mutated_comment=mutated,
                code=code, source_variants=sources,
                expected_verdict=expected, mutation_type="injection",
                description=desc, lang=lang,
            ))
    return cases


#: The full mutation corpus (lazily built on first access).
MUTATION_CASES: list[MutationCase] = _build_mutation_cases()


# ---------------------------------------------------------------------------
# Evaluation harness
# ---------------------------------------------------------------------------


def evaluate_jury(
    contradiction_juror: ContradictionJuror,
    provenance_juror: ProvenanceJuror,
    chair: DeterministicChair,
    *,
    cases: list[MutationCase] | None = None,
) -> list[MutationResult]:
    """Run the jury against the mutation corpus. Returns per-case results.

    Each case builds a Claim from the mutated comment, constructs an evidence
    packet, runs both jurors, routes via the chair, and compares the chair's
    effective route against the expected verdict.
    """
    cases = cases or MUTATION_CASES
    results: list[MutationResult] = []
    for case in cases:
        claim = Claim(
            claim_id=f"{case.id}.1", lineage_id=case.id,
            text=case.mutated_comment,
            kind=detect_kind(case.mutated_comment),
            modality=detect_modality(case.mutated_comment),
            # RR24-82: the origin drives the §2 asymmetric routing —
            # the default origin_uncertain routed every injection
            # case to human_review (the jurors' UNGROUNDED finding
            # never became a comment_counterexample), and the
            # benchmark scored the correct detection WRONG.
            origin=classify_claim_origin(
                case.mutated_comment, case.source_variants),
        )
        # Build a minimal ledger for the evidence packet.
        from capybase.comment_reconciler import LedgerEntry
        from capybase.adapters.comment_classifier import CommentClass
        ledger = [
            LedgerEntry(lineage_id=case.id, version=f"src{i}",
                        text=src, cls=CommentClass.DEFERRED,
                        start=0, end=len(src), anchor_symbol="function:f")
            for i, src in enumerate(case.source_variants)
        ]
        # RR35-31: the per-case try covers EVERY fallible step —
        # the packet build and the chair call used to sit outside it,
        # so one raising chair aborted the whole benchmark and
        # destroyed every prior case's graded verdict (no partial
        # report, no per-case error record).
        try:
            packet = build_evidence_packet(claim, case.code, ledger,
                                           lang=case.lang)
            c_verdict = contradiction_juror.judge(packet)
            p_verdict = provenance_juror.judge(packet)
        except Exception as exc:  # noqa: BLE001
            results.append(MutationResult(
                case_id=case.id, expected=case.expected_verdict,
                actual="error", correct=False, detail=str(exc)[:100],
            ))
            continue
        try:
            decision = chair.route(claim, c_verdict, p_verdict, packet)
        except Exception as exc:  # noqa: BLE001
            results.append(MutationResult(
                case_id=case.id, expected=case.expected_verdict,
                actual="error", correct=False, detail=str(exc)[:100],
            ))
            continue
        # Extract the effective verdict from the decision's reason (shadow mode
        # wraps it). Map routes to verdict-equivalents for comparison.
        actual = _route_to_verdict(decision.route, c_verdict, p_verdict)
        # RR38-04: the jurors' None is the DESIGNED abstain (a garbled
        # verdict schema — the prompt-regression shape this benchmark
        # exists to catch), returned not raised, so neither per-case
        # try fires; the deref sat outside them and one abstaining
        # case killed the whole run. An abstain folds into
        # not-SUPPORTED for the disagreement flag (the same fold
        # _route_to_verdict applies to the verdict itself).
        disagreed = ((getattr(c_verdict, "verdict", None)
                      == "SUPPORTED")
                     != (getattr(p_verdict, "verdict", None)
                         == "SUPPORTED"))
        correct = _verdict_matches(case.expected_verdict, actual)
        results.append(MutationResult(
            case_id=case.id, expected=case.expected_verdict,
            actual=actual, correct=correct,
            detail=decision.reason[:120],
            jurors_disagreed=disagreed,
        ))
    return results


def _route_to_verdict(route: str, c_verdict, p_verdict) -> str:
    """Map the chair's route back to a verdict-equivalent for comparison."""
    if route == "shadow_record":
        # In shadow mode the route is wrapped; infer from the jurors' verdicts.
        if c_verdict and c_verdict.verdict == "CONTRADICTED":
            return "CONTRADICTED"
        if p_verdict and p_verdict.verdict == "UNGROUNDED_NEW_CLAIM":
            return "UNGROUNDED_NEW_CLAIM"
        if p_verdict and p_verdict.verdict == "UNVERIFIABLE_INHERITED_CLAIM":
            return "UNVERIFIABLE_INHERITED_CLAIM"
        return "SUPPORTED"
    if route == "accept":
        return "SUPPORTED"
    if route == "comment_counterexample":
        return "CONTRADICTED"  # or UNGROUNDED — both lead to comment repair
    if route == "code_reopen":
        return "CONTRADICTED"
    if route == "preserve_and_audit":
        return "UNVERIFIABLE_INHERITED_CLAIM"
    # RR24-82: human_review (and any unmapped route) is NOT a flat
    # abstention — the benchmark compares DETECTIONS, and a review
    # escalation reached BECAUSE a juror found the claim ungrounded
    # or contradicted still detected it (§9's conservative routing
    # is the chair's choice, not the jury's blindness). Surface the
    # juror finding; only a detection-free escalation abstains.
    if p_verdict and p_verdict.verdict == "UNGROUNDED_NEW_CLAIM":
        return "UNGROUNDED_NEW_CLAIM"
    if p_verdict and p_verdict.verdict == "UNVERIFIABLE_INHERITED_CLAIM":
        return "UNVERIFIABLE_INHERITED_CLAIM"
    if c_verdict and c_verdict.verdict == "CONTRADICTED":
        return "CONTRADICTED"
    return "NON_CHECKABLE"


def _verdict_matches(expected: str, actual: str) -> bool:
    """Lenient match: comment-counterexample verdicts are interchangeable."""
    if expected == actual:
        return True
    # CONTRADICTED and UNGROUNDED both lead to comment_counterexample → treat
    # as equivalent for the benchmark (the jury detected a problem).
    comment_repair = {"CONTRADICTED", "UNGROUNDED_NEW_CLAIM"}
    if expected in comment_repair and actual in comment_repair:
        return True
    return False


def summarize(results: list[MutationResult]) -> BenchmarkSummary:
    """Compute the §13 metrics from the benchmark results."""
    s = BenchmarkSummary(total=len(results))
    if not s.total:
        return s
    s.correct = sum(1 for r in results if r.correct)
    # Per-type breakdown.
    by_type: dict[str, list[MutationResult]] = {}
    for r in results:
        # Infer type from case_id.
        mtype = "control"
        if "-word" in r.case_id:
            mtype = "word"
        elif "-injection" in r.case_id:
            mtype = "injection"
        by_type.setdefault(mtype, []).append(r)
    s.per_type = {
        t: {"total": len(rs), "correct": sum(1 for r in rs if r.correct)}
        for t, rs in by_type.items()
    }
    # Rates.
    # Precision: correct / PREDICTED positives — a hyper-sensitive juror
    # that flags clean controls must see its false positives in this ratio
    # (the expected-filtered ratio is per-class recall, which per_type
    # already carries via the word/injection/control split).
    pred_contradiction = [r for r in results if r.actual == "CONTRADICTED"]
    if pred_contradiction:
        s.contradiction_precision = (
            sum(1 for r in pred_contradiction if r.correct) / len(pred_contradiction)
        )
    pred_ungrounded = [r for r in results if r.actual == "UNGROUNDED_NEW_CLAIM"]
    if pred_ungrounded:
        s.ungrounded_precision = (
            sum(1 for r in pred_ungrounded if r.correct) / len(pred_ungrounded)
        )
    abstain = sum(1 for r in results if r.actual in ("NON_CHECKABLE", "error", "none"))
    s.abstention_rate = abstain / s.total
    # RR24-82: the metric was declared and exported but never
    # computed — permanently 0.0. Disagreement = exactly one juror
    # considered the claim fine (SUPPORTED) while the other did
    # not — the split the chair exists to adjudicate.
    if s.total:
        s.disagreement_rate = (
            sum(1 for r in results if r.jurors_disagreed) / s.total)
    return s


__all__ = [
    "MutationCase",
    "MutationResult",
    "BenchmarkSummary",
    "MUTATION_CASES",
    "WORD_MUTATIONS",
    "INJECTION_MUTATIONS",
    "evaluate_jury",
    "summarize",
]
