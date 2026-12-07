"""Tests for quality scoring: normalization, per-candidate correctness, and the
lexicographic comparator that drives mechanism A/B decisions.

No network — correctness is checked against the blessed corpus, and the
comparator is a pure function. The resolve-side (evaluate_setting) is tested
via the fake-client tests in test_probes.py.
"""

from __future__ import annotations

import pytest

from capybase.calibration_corpus import CALIBRATION_CONFLICTS, CalibrationConflict
from capybase.conflict_model import CandidateResolution, VerificationResult
from capybase.conflict_model import ConflictUnit, ContextBundle
from capybase.quality import (
    ConflictScore,
    SettingScore,
    _is_correct,
    compare_scores,
    evaluate_setting,
    normalize_resolved,
    score_candidate,
)


def _cand(text: str, unit_id: str = "u") -> CandidateResolution:
    return CandidateResolution(
        candidate_id="t", unit_id=unit_id, model_name="m",
        prompt_version="v", resolved_text=text,
    )


def _conflict(expected: str, unit_id: str = "u") -> CalibrationConflict:
    return CalibrationConflict(
        title="t",
        unit=ConflictUnit(
            session_id="s", step_index=0, path="p.py", unit_id=unit_id,
            base=__import__("capybase").conflict_model.ConflictSide(label="BASE", text="b"),
            current=__import__("capybase").conflict_model.ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
            replayed=__import__("capybase").conflict_model.ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
            original_worktree_text="b",
        ),
        expected_text=expected,
    )


# ---------------------------------------------------------------------------
# normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        # Spacing variance around structural punctuation collapses to ONE form.
        ('["a", "b"]', '["a","b"]'),
        ('["a","b"]', '["a","b"]'),
        ('[ "a",\n "b" ]', '["a","b"]'),
        # Leading/trailing whitespace stripped.
        ('  x = 1\n\n  ', 'x=1'),
    ],
)
def test_normalize_resolved_collapses_whitespace(text, expected):
    assert normalize_resolved(text) == expected


def test_normalize_equal_spacing_variants_match():
    """The whole point: differently-spaced equivalent text compares equal."""
    a = normalize_resolved('SERVICES = ["core", "s", "r"]')
    b = normalize_resolved('SERVICES=["core","s","r"]')
    assert a == b


def test_normalize_preserves_semantic_content():
    # Punctuation CHARS are kept (only their adjacent spaces removed); case and
    # quote content are untouched.
    assert normalize_resolved('X = "Y"') == 'X="Y"'


# ---------------------------------------------------------------------------
# correctness
# ---------------------------------------------------------------------------


def test_is_correct_exact_match():
    assert _is_correct('["core", "s", "r"]', '["core", "s", "r"]')


def test_is_correct_whitespace_variance():
    assert _is_correct('["core","s","r"]', '["core", "s", "r"]')


def test_is_correct_containment_wrapped_merge():
    # The model wraps the merge with surrounding lines; the blessed content is
    # still present verbatim (normalized) → correct.
    assert _is_correct('header\n["core", "s", "r"]\nfooter', '["core", "s", "r"]')


def test_is_correct_rejects_missing_side():
    # Resolution missing the replayed side — whether dropped or only the
    # current side picked, the merged text is the same wrong input → wrong.
    # (Formerly two exact-replica tests; DEF-5 audit merged them.)
    assert not _is_correct('["core", "s"]', '["core", "s", "r"]')


def test_is_correct_empty_expected_is_false():
    assert not _is_correct("anything", "")


# ---------------------------------------------------------------------------
# score_candidate
# ---------------------------------------------------------------------------


def test_score_candidate_correct_no_verification():
    conflict = _conflict('x = 3')
    s = score_candidate(_cand("x = 3"), conflict)
    assert s.correct is True
    assert s.proxy == 0.0  # no verification features


def test_score_candidate_incorrect():
    conflict = _conflict('x = 3')
    s = score_candidate(_cand("x = 2"), conflict)
    assert s.correct is False


def test_score_candidate_uses_verification_proxy():
    conflict = _conflict('x = 3')
    ver = VerificationResult(
        candidate_id="t", unit_id="u", passed=True,
        features={"syntax_passed": True, "ast_preserved": True,
                  "splice_scope_ok": True, "copied_one_side": False},
    )
    s = score_candidate(_cand("x = 3"), conflict, verification=ver)
    assert s.correct
    assert s.proxy == 3.0  # three positive signals


def test_score_candidate_proxy_penalizes_copied_one_side_and_lsp_errors():
    ver = VerificationResult(
        candidate_id="t", unit_id="u", passed=True,
        features={"copied_one_side": True, "lsp_new_error_count": 2},
    )
    s = score_candidate(_cand("x"), _conflict("x"), verification=ver)
    assert s.proxy == -3.0  # -1 copied, -2 lsp errors


# ---------------------------------------------------------------------------
# compare_scores (the A/B decision rule)
# ---------------------------------------------------------------------------


def _ss(correct: int, proxy: float = 0.0, latency: float = 0.0, total: int = 5) -> SettingScore:
    return SettingScore(n_correct=correct, proxy_sum=proxy, mean_latency_ms=latency,
                        per_conflict=[ConflictScore("t", False, 0, 0) for _ in range(total)])


def test_compare_correctness_dominates():
    a = _ss(correct=4)
    b = _ss(correct=2)
    assert compare_scores(a, b) > 0
    assert compare_scores(b, a) < 0


def test_compare_proxy_breaks_correctness_tie():
    a = _ss(correct=3, proxy=2.0)
    b = _ss(correct=3, proxy=-1.0)
    assert compare_scores(a, b) > 0


def test_compare_latency_breaks_proxy_tie():
    a = _ss(correct=3, proxy=1.0, latency=100)
    b = _ss(correct=3, proxy=1.0, latency=200)
    assert compare_scores(a, b) > 0  # lower latency wins


def test_compare_equal_scores_returns_zero():
    a = _ss(correct=3, proxy=1.0, latency=100)
    b = _ss(correct=3, proxy=1.0, latency=100)
    assert compare_scores(a, b) == 0


def test_compare_used_with_max():
    """``max(..., key=cmp_to_key(compare_scores))`` must pick the most-correct."""
    from functools import cmp_to_key

    scores = [_ss(correct=1), _ss(correct=5), _ss(correct=3)]
    best = max(scores, key=cmp_to_key(compare_scores))
    assert best.n_correct == 5


# ---------------------------------------------------------------------------
# evaluate_setting (integration with the corpus + an injectable resolver)
# ---------------------------------------------------------------------------


def test_evaluate_setting_scores_a_perfect_resolver():
    """A resolver that returns the blessed text for each conflict scores full."""
    def resolve_one(conflict, context, model_cfg):
        return _cand(conflict.expected_text, conflict.unit.unit_id), None, 50.0

    from capybase.config import ModelConfig
    score = evaluate_setting(resolve_one, ModelConfig())
    assert score.n_correct == score.total == len(CALIBRATION_CONFLICTS)
    assert score.mean_latency_ms == 50.0


def test_evaluate_setting_counts_misses():
    def resolve_one(conflict, context, model_cfg):
        # Always returns the wrong answer.
        return _cand("WRONG", conflict.unit.unit_id), None, 10.0

    from capybase.config import ModelConfig
    score = evaluate_setting(resolve_one, ModelConfig())
    assert score.n_correct == 0


def test_evaluate_setting_treats_exception_as_a_miss():
    def resolve_one(conflict, context, model_cfg):
        raise RuntimeError("boom")

    from capybase.config import ModelConfig
    score = evaluate_setting(resolve_one, ModelConfig())
    assert score.n_correct == 0
    assert all("error" in s.detail for s in score.per_conflict)


# ---------------------------------------------------------------------------
# Pass@k / Pass^k (feedback §7.2)
# ---------------------------------------------------------------------------


def test_pass_at_k_single_rep_equals_n_correct_fraction():
    """With k=1: Pass@1 = Pass^1 = n_correct/total."""
    from capybase.quality import evaluate_setting
    from capybase.config import ModelConfig

    def resolve_one(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        # Alternate correct/wrong so n_correct < total.
        idx = conflict.unit.unit_id
        text = conflict.expected_text if idx.endswith("0") else "WRONG"
        return CandidateResolution(
            candidate_id="c", unit_id=idx, model_name="m",
            prompt_version="x", resolved_text=text,
        ), None, 100.0

    score = evaluate_setting(resolve_one, ModelConfig())
    frac = score.n_correct / score.total
    assert score.pass_at_k == frac
    assert score.pass_all_k == frac


def test_pass_at_k_replicated_all_correct():
    """When all reps succeed for every conflict: Pass@k = Pass^k = 1.0."""
    from capybase.quality import evaluate_setting_replicated
    from capybase.config import ModelConfig

    def resolve_one(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        return CandidateResolution(
            candidate_id="c", unit_id=conflict.unit.unit_id, model_name="m",
            prompt_version="x", resolved_text=conflict.expected_text,
        ), None, 100.0

    score = evaluate_setting_replicated(resolve_one, ModelConfig(), n_reps=3)
    assert score.pass_at_k == 1.0
    assert score.pass_all_k == 1.0


def test_pass_at_k_replicated_partial():
    """When a conflict succeeds on 1-of-3 reps: Pass@k includes it, Pass^k doesn't."""
    from capybase.quality import evaluate_setting_replicated
    from capybase.config import ModelConfig

    call_counts: dict[str, int] = {}

    def resolve_one(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        key = conflict.unit.unit_id
        call_counts[key] = call_counts.get(key, 0) + 1
        # Rep 1 correct, reps 2-3 wrong.
        text = conflict.expected_text if call_counts[key] == 1 else "WRONG"
        return CandidateResolution(
            candidate_id="c", unit_id=key, model_name="m",
            prompt_version="x", resolved_text=text,
        ), None, 100.0

    score = evaluate_setting_replicated(resolve_one, ModelConfig(), n_reps=3)
    # Every conflict had at least 1 success → Pass@3 = 1.0.
    assert score.pass_at_k == 1.0
    # No conflict had all 3 succeed → Pass^3 = 0.0.
    assert score.pass_all_k == 0.0


def test_rr16_07_bloated_containment_is_not_correct():
    """RR16-07: _is_correct's fallback containment was unbounded — a
    hallucinated candidate containing the blessed snippet as a substring
    was certified correct (probe pre-fix: 300 junk lines + 'return
    None;' -> True), corrupting calibration labels and rankings.
    Containment is bounded now: wrapping the merge with a few
    surrounding lines stays correct; bloat does not."""
    from capybase.quality import _is_correct

    assert _is_correct("return None;", "return None;") is True
    assert _is_correct("fn f() {\n    return None;\n}",
                       "return None;") is True
    assert _is_correct("junk " * 300 + "return None;",
                       "return None;") is False
    assert _is_correct("return None; " * 50, "return None;") is False
    # a long expectation with a normal wrap still passes the bound
    exp = "do_work(); " * 40
    assert _is_correct("ctx {\n" + exp + "\n}", exp) is True


def test_rr17_23_a_failed_rep_is_a_miss_not_a_zero_latency_sample():
    """RR17-23 (fails pre-fix): a failed rep appended 0.0 to
    rep_latencies, so one 4000ms success + four timeouts averaged to
    800ms — the failing endpoint measured 5x FASTER than its one
    completed call. Latency is now measured over completed reps only;
    correctness/agreement/pass@k still count the miss against n_reps."""
    from capybase.quality import evaluate_setting_replicated
    from capybase.config import ModelConfig

    calls = {"n": 0}
    corpus = [(_conflict("resolved"), None)]

    def resolve_one(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        calls["n"] += 1
        if calls["n"] == 1:
            return CandidateResolution(
                candidate_id="c", unit_id="u", model_name="m",
                prompt_version="x", resolved_text=conflict.expected_text,
            ), None, 4000.0
        raise RuntimeError("api timeout")

    score = evaluate_setting_replicated(
        resolve_one, ModelConfig(), corpus=corpus, n_reps=5)
    # the mean is the one COMPLETED call's latency — pre-fix: 800.0
    assert score.mean_latency_ms == 4000.0
    assert score.per_conflict[0].latency_ms == 4000.0
    # the miss still costs correctness: majority vote fails, Pass^k 0
    assert score.per_conflict[0].correct is False
    assert score.pass_all_k == 0.0
    assert score.pass_at_k == 1.0


def test_rr17_23_all_fail_and_all_succeed_controls():
    """The empty-list 0.0 guard: all reps failing keeps latency 0.0
    (there is no completed call to measure), and all-success averages
    every call — both unchanged by the fix."""
    from capybase.quality import evaluate_setting_replicated
    from capybase.config import ModelConfig

    def always_fail(conflict, context, cfg):
        raise RuntimeError("down")

    s = evaluate_setting_replicated(
        always_fail, ModelConfig(),
        corpus=[(_conflict("resolved"), None)], n_reps=3)
    assert s.mean_latency_ms == 0.0
    assert s.per_conflict[0].correct is False

    def always_ok(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        return CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="x", resolved_text=conflict.expected_text,
        ), None, 300.0

    s2 = evaluate_setting_replicated(
        always_ok, ModelConfig(),
        corpus=[(_conflict("resolved"), None)], n_reps=3)
    assert s2.mean_latency_ms == 300.0
    assert s2.pass_all_k == 1.0


def test_rr25_32_latency_dilution_nan_and_bool():
    """RR25-32 (probe verbatim: a 2-conflict corpus where conflict
    2 times out on every rep diluted mean_latency_ms to 50.0 while
    the single-pass form read 100.0 — the all-fail conflict's
    unconditional 0.0ms append made the failing setting look TWICE
    AS FAST; lsp_new_error_count=True subtracted 1.0; and a NaN
    proxy_sum tied a clean 2.0 (nan != 2.0 entered the branch,
    both comparisons read False, comparator returned 0) —
    short-circuiting the latency tie-break). The all-fail
    conflict contributes NO latency sample, bool/non-finite error
    counts refuse, and NaN normalizes to the WORST end."""
    from capybase.config import ModelConfig
    from capybase.conflict_model import CandidateResolution
    from capybase.conflict_model import ContextBundle
    from capybase.quality import (
        SettingScore, _proxy_from_features, compare_scores,
        evaluate_setting_replicated)
    from capybase.calibration_corpus import CalibrationConflict

    def _conf(title):
        from capybase.conflict_model import ConflictSide, ConflictUnit
        unit = ConflictUnit(
            session_id="s", step_index=0, path="p.py",
            unit_id=title,
            base=ConflictSide(label="BASE", text="b"),
            current=ConflictSide(
                label="CURRENT_UPSTREAM_SIDE", text="c"),
            replayed=ConflictSide(
                label="REPLAYED_COMMIT_SIDE", text="r"),
            original_worktree_text="b")
        return CalibrationConflict(title, unit, "b")

    c1, c2 = _conf("c1"), _conf("c2")
    ctx = ContextBundle(primary_text="b")

    def resolve_one(conf, context, cfg):
        if conf.title == "c2":
            raise RuntimeError("timeout")
        cand = CandidateResolution(
            candidate_id="cand", unit_id=conf.unit.unit_id,
            model_name="m", prompt_version="v1",
            resolved_text="b")
        return cand, None, 100.0

    sc = evaluate_setting_replicated(
        resolve_one, ModelConfig(), n_reps=2,
        corpus=[(c1, ctx), (c2, ctx)])
    assert sc.mean_latency_ms == 100.0   # not 50.0

    assert _proxy_from_features(
        {"lsp_new_error_count": True}) == 0.0
    assert _proxy_from_features(
        {"lsp_new_error_count": float("nan")}) == 0.0
    assert _proxy_from_features(
        {"lsp_new_error_count": 2}) == -2.0   # honest counts count

    s_nan = SettingScore(n_correct=1, proxy_sum=float("nan"),
                         mean_latency_ms=500.0)
    s_good = SettingScore(n_correct=1, proxy_sum=2.0,
                          mean_latency_ms=100.0)
    assert compare_scores(s_nan, s_good) < 0   # garbage loses
    # a NaN latency is the WORST latency, not a tie
    s_lnan = SettingScore(n_correct=1, proxy_sum=2.0,
                          mean_latency_ms=float("nan"))
    s_lgood = SettingScore(n_correct=1, proxy_sum=2.0,
                           mean_latency_ms=100.0)
    assert compare_scores(s_lnan, s_lgood) < 0
    assert compare_scores(s_lgood, s_lnan) > 0
    assert compare_scores(s_good, s_good) == 0


def test_the_settings_annotations_resolve():
    """evaluate_setting's and its twin's annotations named ContextBundle,
    which the module never imported: the strings stood only because the
    module postpones its annotations, and reading them back raised."""
    import typing

    from capybase import quality

    for fn in (quality.evaluate_setting, quality.evaluate_setting_replicated):
        hints = typing.get_type_hints(fn)
        assert hints["resolve_one"].__args__[1].__name__ == "ContextBundle"
