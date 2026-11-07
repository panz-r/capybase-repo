"""Round 38 (REVIEW-REPORT-26) Phase 4 pins — the harness tier.

RR38-04: evaluate_jury dereferences the jurors' documented None
(abstain) OUTSIDE the per-case try — the seat RR35-31's fix comment
claims to cover; one abstaining case killed the whole benchmark run
(no partial report — the exact harm RR35-31 entered).

RR38-05 (via RF-749): the main verdict loop loads frozen artifacts
unguarded — one truncated jury_verdict/*.json destroyed the entire
corpus replay while four sibling seats of the same reader class
carry the module's own corrupt-artifact skip-and-continue doctrine.

RR38-06: the verbatim-invariant's language detection ran PER BUFFER
on the very lines a comment-only pass may rewrite — one buffer's
before/after classified under DIFFERENT lexers and the multiset
compare false-failed the canary on a lawful comment-only change.
"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace


def test_rr38_04_abstain_juror_produces_rows_not_a_crash():
    """Red pre-fix: AttributeError 'NoneType' object has no attribute
    'verdict' out of the harness — the garbled-schema abstain is a
    DESIGNED return (the prompt-regression shape the benchmark exists
    to catch), and it destroyed every prior case's graded verdict."""
    from capybase.jury_benchmark import (
        MUTATION_CASES, evaluate_jury)

    class GarbledJuror:
        def judge(self, packet):
            return None            # the documented abstain

    class OkJuror:
        def judge(self, packet):
            v = SimpleNamespace(verdict="SUPPORTED", evidence_ids=[])
            return v

    class Chair:
        def route(self, claim, c_verdict, p_verdict, packet):
            return SimpleNamespace(
                route="shadow_record",
                reason="chair: one juror abstained (None)")

    results = evaluate_jury(GarbledJuror(), OkJuror(), Chair(),
                            cases=MUTATION_CASES[:2])
    assert len(results) == 2                     # pre-fix: crash
    assert all(r.actual != "error" for r in results)


def test_rr38_05_truncated_verdict_named_not_fatal():
    """Red pre-fix: json.JSONDecodeError out of the loop — one corrupt
    artifact among the corpus destroyed the entire deliverable (no
    route distribution, no per-claim mismatches for the healthy
    sessions). The skip must be NAMED (the module's own doctrine),
    never silent."""
    from capybase.jury_replay import replay_session
    with tempfile.TemporaryDirectory() as td:
        ca = Path(td) / "sess1" / "comment_artifacts"
        vd = ca / "jury_verdict"
        vd.mkdir(parents=True)
        (ca / "frozen_code").mkdir()
        (ca / "frozen_code" / "f.txt").write_text(
            "def a():\n    return 1\n", encoding="utf-8")
        (vd / "v1.json").write_text(json.dumps({
            "claim_id": "c.1", "claim_text": "the helper is pure",
        }), encoding="utf-8")
        (vd / "v2.json").write_text(
            '{"claim_id": "c.2", "claim_t', encoding="utf-8")  # torn
        res = replay_session("case1", "sess1", Path(td) / "sess1")
        assert not res.skipped                   # pre-fix: raises
        assert len(res.claim_replays) == 1       # the healthy verdict
        assert res.verdict_files_replayed == 2
        assert res.corrupt_artifacts == ["v2.json"]   # named, never
        #                     silent — and the idempotency leg re-read
        #                     the same dir without crashing either.
        assert res.idempotent


def test_rr38_06_language_detected_once_per_session():
    """Red pre-fix: per-buffer detection read the COMMENT lines — a
    python buffer whose comment mentions rust idioms classified rust
    before the pass and python after, the executable-token multisets
    disagreed, and the canary exited 1 on a lawful comment-only
    rewrite."""
    from capybase.jury_replay import _check_verbatim_byte_identical
    with tempfile.TemporaryDirectory() as td:
        case = Path(td) / "case1" / "sess1" / "comment_artifacts"
        case.mkdir(parents=True)
        (case / "frozen_code").mkdir()
        (case / "frozen_code" / "f.txt").write_text(
            "def a():\n    return 1\n", encoding="utf-8")
        before = case / "candidate_before"
        after = case / "candidate_after"
        before.mkdir()
        after.mkdir()
        (before / "b1.txt").write_text(
            "def a():\n    return 1\n"
            "# wraps impl Display and fn fmt and let mut x helpers\n",
            encoding="utf-8")
        (after / "a1.txt").write_text(
            "def a():\n    return 1\n"
            "# wraps the Display trait helpers\n",
            encoding="utf-8")
        # the comment-only pass keeps the executable tokens — True
        assert _check_verbatim_byte_identical(Path(td)) is True
        # Control: a TRUE executable change still fails the check
        # (the canary's stop must stay a stop for real mismatches).
        (after / "a1.txt").write_text(
            "def a():\n    return 2\n"
            "# wraps the Display trait helpers\n",
            encoding="utf-8")
        assert _check_verbatim_byte_identical(Path(td)) is False
