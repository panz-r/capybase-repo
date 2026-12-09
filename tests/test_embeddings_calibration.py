"""Tests for the embeddings-calibration corpus + quantile-gap calibrator.

Covers: the similarity-probe corpus is well-formed; the calibrator derives
sensible thresholds from controlled score distributions; the quantile-gap lands
in the valley; the three estimates are recorded; failures degrade gracefully.
"""

from __future__ import annotations

import pytest

from capybase.embeddings_corpus import SIMILARITY_PROBES, probes
from capybase.embeddings_calibration import (
    DEFAULT_MIN_SIMILARITY,
    EmbeddingCalibration,
    _largest_gap_threshold,
    _percentile,
    calibrate_thresholds,
)


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------


def test_corpus_nonempty():
    assert len(SIMILARITY_PROBES) >= 6


def test_corpus_accessor_returns_copy():
    a = probes()
    a.append(a[0])
    b = probes()
    assert len(b) < len(a)  # mutating the returned list doesn't affect the source


def test_corpus_probes_well_formed():
    for p in SIMILARITY_PROBES:
        assert p.query and p.related and p.unrelated
        assert p.label
        assert p.language in ("python", "rust")


def test_corpus_spans_languages():
    langs = {p.language for p in SIMILARITY_PROBES}
    assert "python" in langs
    assert "rust" in langs


def test_corpus_related_differs_from_unrelated():
    """Each probe's related and unrelated texts are genuinely different."""
    for p in SIMILARITY_PROBES:
        assert p.related != p.unrelated


def test_corpus_size_in_target_band():
    """Enough probes to fit a stable isotonic transform and yield well-separated
    related/unrelated distributions. Target band is 24-32 (breadth over depth)."""
    n = len(SIMILARITY_PROBES)
    assert 24 <= n <= 32, f"corpus has {n} probes; expected 24-32"


def test_corpus_labels_unique():
    """Labels are report tags — they must be unique so a calibration report can
    attribute each probe without ambiguity."""
    labels = [p.label for p in SIMILARITY_PROBES]
    assert len(set(labels)) == len(labels)


def test_corpus_balanced_language_coverage():
    """Both languages carry enough probes to measure per-language drift later."""
    from collections import Counter

    counts = Counter(p.language for p in SIMILARITY_PROBES)
    assert counts["python"] >= 8
    assert counts["rust"] >= 5


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------


def test_percentile_single_value():
    assert _percentile([0.5], 50) == 0.5


def test_percentile_basic():
    assert _percentile([0.0, 1.0], 50) == 0.5
    assert _percentile([0.0, 1.0], 0) == 0.0
    assert _percentile([0.0, 1.0], 100) == 1.0


def test_percentile_empty():
    assert _percentile([], 50) == 0.0


def test_percentile_interp():
    # 10th percentile of [0, 10, 20, 30, 40]
    assert abs(_percentile([0, 10, 20, 30, 40], 10) - 4.0) < 0.01


def test_largest_gap_well_separated():
    """Related high, unrelated low, clear gap → threshold in the gap."""
    t = _largest_gap_threshold([0.8, 0.85, 0.9], [0.2, 0.25, 0.3])
    assert 0.3 < t < 0.8  # lands between the clusters


def test_largest_gap_tolerates_outliers():
    """A few unrelated outliers in the related zone don't move the threshold
    out of the main gap."""
    t = _largest_gap_threshold(
        [0.997, 0.998, 0.999, 1.0, 0.997, 0.998, 0.999, 1.0],
        [0.196, 0.5, 0.6, 0.9999, 0.196, 0.5, 0.6, 0.9999],
    )
    # The main gap is between ~0.6 and ~0.997; threshold lands there.
    assert 0.6 < t < 0.997


def test_largest_gap_empty():
    assert _largest_gap_threshold([], []) == DEFAULT_MIN_SIMILARITY


# ---------------------------------------------------------------------------
# calibrate_thresholds — with a fake client
# ---------------------------------------------------------------------------


class _DomainFakeClient:
    """Maps texts to 2D vectors by domain so related pairs are close."""

    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        vecs = []
        for t in texts:
            if any(k in t for k in ["rust", "fn ", "impl", "const", "enum", "struct"]):
                base = [0.9, 0.1]
            else:
                base = [0.1, 0.9]
            noise = (len(t) % 7) * 0.01
            vecs.append([base[0] + noise, base[1] - noise])
        return vecs


class _FailingClient:
    def embed(self, texts):
        raise RuntimeError("server down")


class _MismatchClient:
    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        # Return wrong count
        return [[0.1, 0.2] for _ in range(len(texts) - 1)]


def test_calibrate_succeeds_with_realistic_client():
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.ok
    assert 0.0 < cal.min_similarity <= 1.0
    assert cal.related.count == len(SIMILARITY_PROBES)
    assert cal.unrelated.count == len(SIMILARITY_PROBES)
    # Related scores should be higher than unrelated on average.
    assert cal.related.mean > cal.unrelated.mean


def test_calibrate_records_all_three_estimates():
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.ok
    d = cal.to_dict()
    ests = d["estimates"]
    assert "quantile_gap" in ests
    assert "related_p10" in ests
    assert "unrelated_p90" in ests


def test_calibrate_envelope_has_distributions():
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    d = cal.to_dict()
    assert d["related"]["count"] > 0
    assert "min" in d["related"] and "max" in d["related"] and "mean" in d["related"]
    assert d["unrelated"]["count"] > 0


def test_calibrate_failed_endpoint_keeps_default():
    cal = calibrate_thresholds(_FailingClient(), embeddings_model="embed")
    assert not cal.ok
    assert cal.min_similarity == DEFAULT_MIN_SIMILARITY
    assert any("failed" in n for n in cal.notes)


def test_calibrate_count_mismatch_keeps_default():
    cal = calibrate_thresholds(_MismatchClient(), embeddings_model="embed")
    assert not cal.ok
    assert cal.min_similarity == DEFAULT_MIN_SIMILARITY


def test_calibrate_model_recorded():
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="qwen-embed")
    assert cal.model == "qwen-embed"
    assert cal.to_dict()["model"] == "qwen-embed"


def test_calibrate_threshold_separates_classes():
    """The derived threshold should separate the related/unrelated distributions:
    most related scores above it, most unrelated below."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.ok
    # The threshold should be below the related mean and above the unrelated mean
    # (for a well-behaved model on this corpus).
    assert cal.min_similarity < cal.related.mean
    # RR47-19 (RR46-84's unclaimed separation leg): the docstring
    # claims TWO-SIDED separation — the second side was never driven
    # (an accept-everything threshold — min_similarity pinned at the
    # floor, below BOTH means — passed the one-sided check).
    assert cal.min_similarity > cal.unrelated.mean, (
        f"an accept-everything threshold: {cal.min_similarity} sits "
        f"below the unrelated mean {cal.unrelated.mean}")


def test_to_dict_roundtrip_shape():
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    d = cal.to_dict()
    assert isinstance(d, dict)
    assert d["ok"] is True
    assert "probed_at" in d
    assert isinstance(d["notes"], list)


# ---------------------------------------------------------------------------
# Overlap-fallback branch (the "weak model" path)
# ---------------------------------------------------------------------------


class _ZeroVectorClient:
    """Every text embeds to the zero vector — cosine is 0.0 for every pair.

    This is the degenerate 'distributions overlap entirely' case: related and
    unrelated scores are indistinguishable, so the quantile-gap estimate
    collapses to 0 and the calibrator must fall back to the conservative floor
    (unrelated_p90) rather than admit every conflict as a few-shot match.
    """

    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        return [[0.0, 0.0, 0.0] for _ in texts]


def test_overlap_fallback_applies_conservative_floor():
    """When the quantile-gap collapses (overlap), the fallback runs
    the conservative reference — and its DEGENERATE sub-case refuses.

    MOVED-LAW PIN (RR35-20): the old form asserted ok=True with
    min_similarity == unrelated_p90 == 0.0 on the all-zero endpoint —
    the exact permissive floor the finding kills (0.0 admits every
    non-negative cosine, strictly worse than the 0.35 default, with
    a green report). The degenerate endpoint now REFUSES: ok=False,
    the documented default floor kept, the degeneracy named."""
    from capybase.embeddings_calibration import DEFAULT_MIN_SIMILARITY
    cal = calibrate_thresholds(_ZeroVectorClient(), embeddings_model="embed")
    assert not cal.ok          # the endpoint answered; the model is degenerate
    # Both distributions are all zeros → gap_threshold collapsed to 0.0 →
    # the fallback fired → the conservative reference was ALSO 0.0 → the
    # refusal (the whole envelope carries the documented defaults).
    assert cal.quantile_gap == DEFAULT_MIN_SIMILARITY
    assert cal.min_similarity == DEFAULT_MIN_SIMILARITY   # never 0.0
    assert any("overlap" in n for n in cal.notes)
    assert any("degenerate" in n for n in cal.notes)


def test_overlap_fallback_recorded_envelope_carries_note():
    """The overlap + degeneracy notes survive into the serialized
    envelope (so the report/profile tells the user the model is too
    weak for reliable RAG — and that the permissive floor was
    REFUSED, the default kept). MOVED-LAW PIN (RR35-20): ok=False."""
    from capybase.embeddings_calibration import DEFAULT_MIN_SIMILARITY
    cal = calibrate_thresholds(_ZeroVectorClient(), embeddings_model="embed")
    d = cal.to_dict()
    assert d["ok"] is False
    assert d["min_similarity"] == DEFAULT_MIN_SIMILARITY
    assert any("overlap" in n for n in d["notes"])
    assert any("degenerate" in n for n in d["notes"])


class _ConstantVectorClient:
    """Every text embeds to the SAME non-zero vector — cosine is 1.0 for every
    pair. A different degeneracy: the gap is well-defined (0) but at the top of
    the range, so the fallback does NOT fire; the threshold is a valid positive
    value. Guards against the fallback over-triggering."""

    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        return [[1.0, 0.5] for _ in texts]


def test_constant_vectors_do_not_trigger_overlap_fallback():
    """A constant-vectors model (all cosine 1.0) has a positive median-midpoint
    threshold, so the conservative fallback must NOT fire (no overlap note)."""
    cal = calibrate_thresholds(_ConstantVectorClient(), embeddings_model="embed")
    assert cal.ok
    assert cal.min_similarity > 0.0
    assert not any("overlap" in n for n in cal.notes)


# ---------------------------------------------------------------------------
# Score calibration (§2.1): isotonic transform + 3-zone thresholds (§3.2)
# ---------------------------------------------------------------------------


def test_isotonic_fit_produced_on_well_separated_model():
    """A well-separated model (related high, unrelated low) yields an isotonic
    transform with recorded breakpoints and an ordered green/amber/red zone."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.ok
    assert cal.has_isotonic_fit
    assert len(cal.isotonic_points) > 0
    # green (high-confidence band) >= amber (borderline) >= red (hard floor).
    assert cal.green_threshold >= cal.amber_threshold >= cal.red_threshold
    # The classes separate on the calibrated scale.
    assert cal.ks_separation > 0.0


def test_isotonic_transform_is_monotone():
    """The calibrated transform is monotone-nondecreasing: higher raw cosine ->
    higher-or-equal calibrated score. (Isotonic regression's defining property.)"""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.has_isotonic_fit
    raws = sorted({p[0] for p in cal.isotonic_points})
    cals = [cal.calibrated_score(r) for r in raws]
    assert cals == sorted(cals)
    # The calibrated score of a high raw value exceeds a low raw value's.
    assert cal.calibrated_score(raws[-1]) >= cal.calibrated_score(raws[0])


def test_calibrated_score_is_identity_without_fit():
    """No isotonic fit (overlap/weak model) -> calibrated_score returns the raw
    value unchanged (the floor is then evaluated on the raw scale as before)."""
    cal = calibrate_thresholds(_ZeroVectorClient(), embeddings_model="embed")
    assert not cal.has_isotonic_fit
    assert cal.calibrated_score(0.42) == 0.42


def test_overlap_drops_isotonic_fit_keeps_raw_floor():
    """When the model is too weak (overlap), the isotonic fit is
    dropped. MOVED-LAW PIN (RR35-20): on the degenerate all-zero
    endpoint the raw floor is the refused default (never the 0.0
    permissive cut); ok=False."""
    from capybase.embeddings_calibration import DEFAULT_MIN_SIMILARITY
    cal = calibrate_thresholds(_ZeroVectorClient(), embeddings_model="embed")
    assert not cal.ok
    assert not cal.has_isotonic_fit
    assert cal.isotonic_points == []
    # the raw floor refused — the documented default stands in
    assert cal.min_similarity == DEFAULT_MIN_SIMILARITY


def test_zones_and_isotonic_roundtrip_via_to_dict():
    """The isotonic points + zones survive serialization (to_dict)."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    d = cal.to_dict()
    assert d["ok"] is True
    assert "zones" in d and {"green", "amber", "red"} <= set(d["zones"])
    assert isinstance(d["isotonic_points"], list)
    assert all(isinstance(p, list) and len(p) == 2 for p in d["isotonic_points"])
    assert d["ks_separation"] > 0.0


def test_from_dict_roundtrips_isotonic_and_zones():
    """from_dict reconstructs the full envelope incl. the transform + zones, and
    the reconstructed transform scores identically (within the 4dp serialization
    rounding that to_dict deliberately applies)."""
    from capybase.embeddings_calibration import EmbeddingCalibration

    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    again = EmbeddingCalibration.from_dict(cal.to_dict())
    assert again.has_isotonic_fit
    assert len(again.isotonic_points) == len(cal.isotonic_points)
    # Thresholds round to 4dp on serialization.
    assert again.green_threshold == pytest.approx(cal.green_threshold, abs=1e-4)
    assert again.red_threshold == pytest.approx(cal.red_threshold, abs=1e-4)
    assert again.ks_separation == pytest.approx(cal.ks_separation, abs=1e-4)
    # The reconstructed transform scores a known raw value within rounding.
    raw = cal.isotonic_points[0][0]
    assert again.calibrated_score(raw) == pytest.approx(
        cal.calibrated_score(raw), abs=1e-3
    )


def test_from_dict_tolerant_of_pre_isotonic_envelope():
    """An old envelope (pre-isotonic, missing zones/isotonic_points) still loads,
    with the additive fields defaulting gracefully."""
    from capybase.embeddings_calibration import EmbeddingCalibration

    old_envelope = {
        "model": "embed",
        "min_similarity": 0.4,
        "estimates": {"quantile_gap": 0.4, "related_p10": 0.6, "unrelated_p90": 0.3},
        "related": {"count": 8, "min": 0.5, "max": 0.9, "mean": 0.7},
        "unrelated": {"count": 8, "min": 0.1, "max": 0.35, "mean": 0.2},
        "ok": True,
        "probed_at": "2026-06-27T00:00:00+00:00",
        "notes": [],
    }
    cal = EmbeddingCalibration.from_dict(old_envelope)
    assert cal.min_similarity == 0.4
    assert not cal.has_isotonic_fit
    assert cal.isotonic_points == []
    assert cal.green_threshold == 0.0
    # Identity transform (no fit) -> calibrated_score returns raw unchanged.
    assert cal.calibrated_score(0.4) == 0.4


def test_old_envelope_keys_still_present():
    """Backward-compat: the pre-isotonic envelope keys all still appear in
    to_dict (existing readers/tests aren't broken by the additive zones)."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    d = cal.to_dict()
    for key in (
        "model", "min_similarity", "estimates", "related", "unrelated",
        "ok", "probed_at", "notes",
    ):
        assert key in d, f"missing legacy key: {key}"
    assert "quantile_gap" in d["estimates"]
    assert "related_p10" in d["estimates"]
    assert "unrelated_p90" in d["estimates"]


# ---------------------------------------------------------------------------
# Robust estimators ( 2 §3.1 Huber, §4.1 MAD zones)
# ---------------------------------------------------------------------------


def test_score_distribution_records_median_and_mad():
    """The distribution summary now carries the robust median/MAD alongside
    mean/min/max — the data drift detection compares on."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.related.count > 0
    assert isinstance(cal.related.median, float)
    assert isinstance(cal.related.mad, float)
    # to_dict surfaces them.
    d = cal.to_dict()
    assert "median" in d["related"] and "mad" in d["related"]


def test_envelope_records_fit_loss_and_zone_method():
    """The provenance fields (fit_loss, zone_method) are recorded for
    transparency (RR55-19: the DETERMINISTIC values per fixture — the
    old `in ("l2", "huber")` vocabulary legs could not fail short of
    inventing a loss name, RR46-82's shape at this seat)."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.fit_loss == "huber"       # the label-noise fixture
    assert cal.zone_method == "percentile"
    d = cal.to_dict()
    assert d["fit_loss"] == cal.fit_loss
    assert d["zone_method"] == cal.zone_method
    assert "related_mad" in d and "unrelated_mad" in d


def test_fit_loss_and_zone_method_roundtrip():
    """The provenance fields survive to_dict/from_dict."""
    from capybase.embeddings_calibration import EmbeddingCalibration

    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    again = EmbeddingCalibration.from_dict(cal.to_dict())
    assert again.fit_loss == cal.fit_loss
    assert again.zone_method == cal.zone_method
    assert again.related_mad == pytest.approx(cal.related_mad, abs=1e-4)


def test_from_dict_tolerant_of_pre_robust_envelope():
    """An old envelope (pre-Huber/MAD) omits the new fields — loads with defaults."""
    from capybase.embeddings_calibration import EmbeddingCalibration

    old = {
        "model": "embed", "min_similarity": 0.4, "ok": True, "probed_at": "",
        "estimates": {"quantile_gap": 0.4, "related_p10": 0.6, "unrelated_p90": 0.3},
        "related": {"count": 8, "min": 0.5, "max": 0.9, "mean": 0.7},
        "unrelated": {"count": 8, "min": 0.1, "max": 0.35, "mean": 0.2},
        "isotonic_points": [[0.1, 0.0], [0.9, 1.0]],
        "zones": {"green": 0.7, "amber": 0.6, "red": 0.5},
        "ks_separation": 0.8, "notes": [],
    }
    cal = EmbeddingCalibration.from_dict(old)
    assert cal.fit_loss == "l2"  # default
    assert cal.zone_method == "mad"  # default
    assert cal.related.median == 0.0  # absent → default
    assert cal.related_mad == 0.0


def test_overlap_fallback_uses_percentile_zones_when_mad_zero():
    """RR55-19 (re-titled law): a degenerate (zero-vector) model
    produces MAD=0 calibrated scores — the PRE-RR25-17 law this name
    taught ("falls back to percentile zones") is superseded by the
    zone-reset law the body pins: the fit is dropped, the zones are
    zeroed, zone_method says "none" (calibrated-scale numbers must
    never judge raw cosines)."""
    cal = calibrate_thresholds(_ZeroVectorClient(), embeddings_model="embed")
    # The fit is dropped entirely on full overlap, so no zones either way —
    # confirm the never-raise contract holds and zone_method is a valid
    # value. RR25-17: "none" joined the vocabulary — the zones are
    # reset to 0.0 with the dropped fit (calibrated-scale numbers
    # must never judge raw cosines), and the method says so.
    # MOVED-LAW PIN (RR35-20): the degenerate endpoint refuses
    # (ok=False, the default floor kept) — the vocabulary and
    # never-raise contracts unchanged.
    # the raw-scale RR35-20 refusal fires BEFORE the isotonic block:
    # both provenance fields ride their untouched initializers
    # (fit_loss "l2", zone_method "mad" — never reached by a branch)
    assert cal.zone_method == "mad"
    assert cal.green_threshold == 0.0
    assert cal.fit_loss == "l2"
    assert cal.ok is False


def test_label_noise_triggers_huber_refit():
    """When the L2 fit shows a large robust-sigma residual (label noise), the
    calibrator refits under Huber loss and records fit_loss='huber' + a note.

    The _DomainFakeClient's keyword-based separation produces exactly such a
    residual pattern, so it serves as the noise case here."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.fit_loss == "huber"
    assert any("Huber" in n or "noise" in n for n in cal.notes)
    # RR55-12: the note NAMES the probe(s) — the corpus's ``label``
    # field is read (the dataclass docstring's "a short tag for the
    # report" is true now; the old anonymous note left it unread while
    # the validator enforced non-emptiness on it)
    noise_note = next(n for n in cal.notes if "noise" in n)
    assert "probe(s)" in noise_note and "[" in noise_note, noise_note


def test_clean_model_keeps_l2_fit():
    """A model whose L2 residuals are all within the robust threshold keeps the
    L2 fit (fit_loss='l2'). Built by a fake with no residual outliers."""

    class _IdenticalVectorsClient:
        """RR55-19 (renamed — the old _CleanSeparationClient name and
        docstring claimed separation the fixture never had): every
        text maps to the SAME vector, so every cosine is 1.0 — the
        degenerate-identical shape. The L2 fit rides the degeneracy
        (RR46-82's probed law), and the pin is the NEGATIVE leg: a
        model with no residual outliers is NEVER Huber-refit."""
        def embed(self, texts):
            if isinstance(texts, str):
                texts = [texts]
            return [[1.0, 0.0] for _ in texts]

    cal = calibrate_thresholds(_IdenticalVectorsClient(), embeddings_model="embed")
    # RR46-82: the honest law on THIS fixture (probed: identical
    # vectors degenerate to an L2 fit, not a drop — the comment's
    # "fit dropped" claim was wrong too); the old `in ("l2", "huber")`
    # assert could not fail short of inventing a loss name. The
    # NEGATIVE leg of the refit trigger: a clean model is NEVER
    # Huber-refit.
    assert cal.fit_loss == "l2", cal.fit_loss

    # the discriminating clean case: REAL separation, small residuals —
    # L2 kept, never Huber
    class _RealSeparationClient:
        def embed(self, texts):
            if isinstance(texts, str):
                texts = [texts]
            out = []
            for t in texts:
                # keyword axis: related queries share the token
                v = 1.0 if ("capybase" in t or "merge" in t) else 0.0
                out.append([v, 1.0 - v])
            return out

    cal2 = calibrate_thresholds(_RealSeparationClient(),
                                embeddings_model="embed")
    assert cal2.fit_loss in ("l2", None), cal2.fit_loss
    assert cal2.fit_loss != "huber", "a clean model must not Huber-refit"


def test_zones_remain_ordered_on_separated_model():
    """Regardless of MAD vs percentile path, green >= amber >= red holds on a
    well-separated model (the zone invariant downstream code relies on)."""
    cal = calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    # RR46-84: the arm is ASSERTED (the old `if has_isotonic_fit` ran
    # zero assertions when fixture drift dropped the fit — silent
    # pass); the sibling pin proves the fit on this fixture today
    assert cal.has_isotonic_fit, (
        "fixture drift: the DomainFakeClient no longer produces an "
        "isotonic fit — fix the fixture, do not skip the zone law")
    assert cal.green_threshold >= cal.amber_threshold >= cal.red_threshold


# ---------------------------------------------------------------------------
# Offline drift detection ( 2 §7) — compare_calibration
# ---------------------------------------------------------------------------


def _cal(
    *,
    related_median=0.9, related_mad=0.05,
    unrelated_median=0.2, unrelated_mad=0.05,
    ks_separation=0.8, count=24,
):
    """Build an EmbeddingCalibration with controlled summary statistics for drift
    tests (the comparison uses medians/MAD/KS, not raw scores)."""
    from capybase.embeddings_calibration import EmbeddingCalibration, ScoreDistribution

    return EmbeddingCalibration(
        model="embed", min_similarity=0.6, quantile_gap=0.6,
        related_p10=0.8, unrelated_p90=0.4,
        related=ScoreDistribution(count, 0.5, 0.99, related_median, related_median, related_mad),
        unrelated=ScoreDistribution(count, 0.05, 0.4, unrelated_median, unrelated_median, unrelated_mad),
        ok=True, probed_at="",
        ks_separation=ks_separation,
        related_mad=related_mad, unrelated_mad=unrelated_mad,
    )


def test_drift_identical_distributions_not_drifted():
    """Same medians/MAD/KS → no drift."""
    from capybase.embeddings_calibration import compare_calibration

    base = _cal()
    report = compare_calibration(base, base)
    assert not report.drifted
    assert report.reasons == []


def test_drift_median_shift_flagged():
    """A related-median shift beyond 2·baseline-σ is flagged as drift."""
    from capybase.embeddings_calibration import compare_calibration

    # baseline MAD 0.02 → shift threshold 2·(1.4826·0.02) ≈ 0.059.
    base = _cal(related_median=0.9, related_mad=0.02)
    # Shift related median up to 0.99 (Δ 0.09 > 0.059) → flagged.
    moved = _cal(related_median=0.99, related_mad=0.02)
    report = compare_calibration(moved, base)
    assert report.drifted
    assert any("related" in r and "median" in r for r in report.reasons)
    assert report.related_median_shift == pytest.approx(0.09, abs=1e-9)


def test_drift_dispersion_change_flagged():
    """A MAD ratio outside [0.5, 2.0] is flagged (scale/dispersion drift)."""
    from capybase.embeddings_calibration import compare_calibration

    base = _cal(related_mad=0.05)
    spread = _cal(related_mad=0.20)  # ratio 4.0 → outside band
    report = compare_calibration(spread, base)
    assert report.drifted
    assert any("dispersion" in r for r in report.reasons)
    assert report.related_mad_ratio == pytest.approx(4.0)


def test_drift_separation_change_flagged():
    """A KS-separation swing > 0.15 is flagged (class-separation drift)."""
    from capybase.embeddings_calibration import compare_calibration

    base = _cal(ks_separation=0.8)
    worse = _cal(ks_separation=0.5)  # Δ = -0.3
    report = compare_calibration(worse, base)
    assert report.drifted
    assert any("separation" in r and "degraded" in r for r in report.reasons)
    assert report.ks_separation_delta == pytest.approx(-0.3)


def test_drift_small_shift_within_tolerance_not_flagged():
    """A median shift within 2·baseline-σ is NOT drift (avoid false positives)."""
    from capybase.embeddings_calibration import compare_calibration

    base = _cal(related_median=0.9, related_mad=0.05)
    # Shift within tolerance: 2·(1.4826·0.05) ≈ 0.148; shift 0.05 is well within.
    nudged = _cal(related_median=0.95, related_mad=0.05)
    report = compare_calibration(nudged, base)
    assert not report.drifted


def test_drift_degenerate_baseline_not_drifted():
    """A baseline with no data (count=0) yields no drift signal, never raises."""
    from capybase.embeddings_calibration import compare_calibration

    empty = _cal(count=0)
    current = _cal()
    report = compare_calibration(current, empty)
    assert not report.drifted  # nothing to compare against


def test_drift_report_to_dict_roundtrips():
    """The drift report serializes for the JSON payload + stored envelope."""
    from capybase.embeddings_calibration import compare_calibration

    # baseline MAD 0.02 so the median shift (0.09) exceeds the threshold.
    base = _cal(related_mad=0.02)
    moved = _cal(related_median=0.99, related_mad=0.02)
    d = compare_calibration(moved, base).to_dict()
    assert d["drifted"] is True
    assert isinstance(d["reasons"], list) and len(d["reasons"]) >= 1
    assert "related_median_shift" in d
    assert "related_mad_ratio" in d
    assert "ks_separation_delta" in d


def test_rr19_50_the_boundary_is_directional():
    """RR19-50 (fails pre-fix): the gap walk accepted ANY class switch —
    an isolated related OUTLIER below the unrelated cluster produced an
    r→u boundary that won the largest-gap contest and placed the
    threshold BELOW the unrelated scores (probe pre-fix: 0.235 under
    unrelated [0.42, 0.45]) — every unrelated pair then cleared the
    'minimum similarity for related' bar (retrieval pollution) while the
    outlier's sibling related scores sat far above it unexamined. Only a
    u→r switch can host the threshold ('below = unrelated, above =
    related'); with no valid boundary the medians' midpoint stands."""
    # the outlier-wins shape: inverted gap 0.37 beats the valid 0.25
    t = _largest_gap_threshold([0.05, 0.70, 0.72], [0.42, 0.45])
    assert t == (0.45 + 0.70) / 2, t  # the VALID boundary's midpoint
    # clean separation unchanged (the only switch is u->r already)
    t2 = _largest_gap_threshold([0.8, 0.85, 0.9], [0.2, 0.25, 0.3])
    assert t2 == (0.3 + 0.8) / 2, t2
    # fully inverted distributions have NO valid boundary: the medians'
    # midpoint (a weak-model signal, not an inverted threshold)
    t3 = _largest_gap_threshold([0.1, 0.2], [0.8, 0.9])
    assert t3 == (0.15 + 0.85) / 2, t3


def test_rr19_62_well_separated_zones_order_green_over_red(monkeypatch):
    """RR19-62 (fails pre-fix): the zone assignment crossed the classes —
    green rode the UNRELATED median (~0 on a well-separated model: any
    noise scored 'high-confidence green') and red the RELATED median
    (~1: genuine matches rejected below the hard floor). THE INVERSION
    GREW WITH MODEL QUALITY — the mediocre _DomainFakeClient's mid-scale
    calibrated medians masked it (its ordering pin passed by accident of
    distribution, not by formula); the well-separated model, the case
    the zones exist for, inverted fully. Green is now the related
    cluster's LOWER edge, red the unrelated cluster's UPPER edge, the
    percentile fallback the same semantics."""
    from capybase.embeddings_corpus import SimilarityProbe
    import capybase.embeddings_calibration as ec
    # a cleanly-separable corpus: every related pair identical (cosine
    # ~1 with per-text length noise), every unrelated pair orthogonal
    # the fit-surviving witness FIRST (the default corpus — the
    # monkeypatch below swaps in the clean triples, which separate
    # perfectly and hit the refusal above): a crossover client,
    # cleanly separated except a couple of crossover probes, whose
    # pooled interior points keep red above the 0.0 constant (the
    # collapse-to-one-boundary law — RR19-62's overlap branch — keeps
    # the ordering as equality)
    class _CrossoverClient:
        def embed(self, texts):
            if isinstance(texts, str):
                texts = [texts]
            out = []
            for t in texts:
                rust = any(k in t for k in [
                    "rust", "fn ", "impl", "const", "enum", "struct"])
                cross = (not rust) and ("query" not in t) and (len(t) % 5 == 0)
                base = [0.9, 0.1] if (rust or cross) else [0.1, 0.9]
                n = (len(t) % 7) * 0.01
                out.append([base[0] + n, base[1] - n])
            return out

    cal2 = ec.calibrate_thresholds(_CrossoverClient(),
                                   embeddings_model="embed")
    assert cal2.has_isotonic_fit, cal2.notes
    assert cal2.red_threshold > 0.0, cal2.red_threshold
    assert cal2.green_threshold >= cal2.amber_threshold >= cal2.red_threshold
    triples = [SimilarityProbe(
        query=f"fn alpha query {i}", related=f"fn alpha relate {i}",
        unrelated=f"omega other {i}", label="t", language="python")
        for i in range(12)]
    monkeypatch.setattr(ec, "probes", lambda: triples)
    cal = ec.calibrate_thresholds(_DomainFakeClient(),
                                  embeddings_model="embed")
    # RR55-10: the CLEAN separator's fit is REFUSED now — the
    # unrelated class maps to the isotonic floor constant (every
    # calibrated unrelated score exactly 0.0), so the red zone lands
    # AT 0.0 and the runtime floor (red_threshold when a fit is
    # attached) admits every non-negative calibrated score — the
    # corpus's own UNRELATED example rides as few-shot. The raw
    # quantile-gap floor survives (a genuinely measured separation).
    assert not cal.has_isotonic_fit
    assert cal.zone_method == "none"
    assert cal.ok and 0.0 < cal.min_similarity < 1.0
    assert any("red zone" in n for n in cal.notes), cal.notes



def test_rr22_40_failed_probe_never_manufactures_drift():
    """RR22-40 (fails pre-fix — three drift reasons from an outage):
    a failed probe (ok=False — 503, timeout, credentials) carries
    degenerate zeros, and the statistics manufactured a full drift
    alarm (KS Δ -0.8, MAD ratios 0.0) out of a TRANSIENT outage —
    cache invalidation and drift telemetry firing on a connection
    failure. The docstring's own degenerate contract now holds for
    both sides: drifted=False, no reasons."""
    from dataclasses import replace

    from capybase.embeddings_calibration import compare_calibration
    failed = replace(_cal(), ok=False, ks_separation=0.0,
                     related_mad=0.0, unrelated_mad=0.0)
    r = compare_calibration(failed, _cal())
    assert r.drifted is False and r.reasons == []
    r2 = compare_calibration(_cal(), failed)
    assert r2.drifted is False and r2.reasons == []
    # control (green both sides): a genuine drift still fires
    shifted = _cal(related_median=0.4, ks_separation=0.3)
    r3 = compare_calibration(shifted, _cal())
    assert r3.drifted is True and r3.reasons


def test_rr25_17_zone_reset_mad_fallback_and_strict_envelope():
    """RR25-17 (probes verbatim: ks_sep=0 kept zones (0.5, 0.5,
    0.5) on a dropped fit — calibrated-scale numbers that would
    judge RAW cosines; an envelope storing mad inside related
    loaded related_mad 0.0 and every comparison fired a false
    'related score dispersion emerged' drift alarm; ok='false'
    loaded TRUE (bool('false')); a 2-char string pair '12' loaded
    as (1.0, 2.0) and a NaN breakpoint rode in). The zones reset
    with the dropped fit (zone_method 'none'), the mad falls back
    to the nested distribution, and the envelope validates its
    shapes."""
    import math

    from capybase.embeddings_calibration import (
        EmbeddingCalibration, calibrate_thresholds, compare_calibration)

    class IdenticalClient:
        def embed(self, texts):
            vecs = []
            for idx in range(0, len(texts), 3):
                v = [1.0, float((idx // 3) % 5)]
                vecs.extend([v, list(v), list(v)])
            return vecs

    cal = calibrate_thresholds(IdenticalClient(), "m1")
    assert cal.isotonic_points == []
    assert cal.zone_method == "none"
    assert (cal.green_threshold, cal.amber_threshold,
            cal.red_threshold) == (0.0, 0.0, 0.0)

    # nested-mad fallback: no false drift alarm
    d_old = cal.to_dict()
    d_old["related"]["mad"] = 0.05
    d_old.pop("related_mad", None)
    loaded_old = EmbeddingCalibration.from_dict(d_old)
    assert loaded_old.related_mad == 0.05
    cur = EmbeddingCalibration.from_dict(
        {**cal.to_dict(), "related_mad": 0.05})
    rep = compare_calibration(cur, loaded_old)
    assert not rep.drifted, rep.reasons

    # strict envelope: ok is boolean-only, pairs validated, a
    # non-dict envelope fails closed, nested sections tolerate
    bad = EmbeddingCalibration.from_dict({
        "ok": "false",
        "isotonic_points": ["12", [float("nan"), 1.0],
                            [True, 0.5], [0.1, 0.2]]})
    assert bad.ok is False
    # RR55-15: this envelope has NO zones key, so red defaults 0.0 —
    # the pair wall drops even the surviving conforming point (a fit
    # may only ship with 0.0 < red <= 1.0; the old expectation kept
    # the point beside a 0.0 floor — the intake seat's exact disease,
    # admit-everything at runtime)
    assert bad.isotonic_points == []
    assert bad.red_threshold == 0.0
    assert any("intake wall" in n for n in bad.notes), bad.notes
    failed = EmbeddingCalibration.from_dict(42)
    assert not failed.ok and failed.isotonic_points == []
    mixed = EmbeddingCalibration.from_dict(
        {"ok": True, "estimates": "x", "zones": 7,
         "related": "nope", "notes": "string"})
    assert mixed.ok is True and mixed.notes == []
    assert math.isfinite(mixed.min_similarity)


# ---------------------------------------------------------------------------
# RR55-15/16/18/10 — the calibration-wall commit (one refusal family)
# ---------------------------------------------------------------------------

def test_rr55_10_clean_separator_keeps_raw_floor_not_admit_all(monkeypatch):
    """RR55-10: the calibrated retrieval floor vanished to 0.0 exactly
    when the corpus SUCCEEDED — the percentile zone arm computed
    red_t with no `red_t <= 0.0` refusal (unlike RR35-20's raw-scale
    refusal), and a cleanly-separating model maps the unrelated class
    to the isotonic floor constant (every calibrated unrelated score
    exactly 0.0): the fit survived, the envelope persisted ok=True,
    and at runtime `s >= 0.0` admitted everything — the corpus's own
    UNRELATED example as few-shot. The refusal drops the fit (the
    ks_sep path's own law) and keeps the genuinely-measured RAW
    floor; the runtime then judges raw cosines against it."""
    from capybase.embeddings_corpus import SimilarityProbe
    import capybase.embeddings_calibration as ec
    triples = [SimilarityProbe(
        query=f"fn alpha query {i}", related=f"fn alpha relate {i}",
        unrelated=f"omega other {i}", label="t", language="python")
        for i in range(12)]
    monkeypatch.setattr(ec, "probes", lambda: triples)
    cal = ec.calibrate_thresholds(_DomainFakeClient(), embeddings_model="embed")
    assert cal.ok
    assert not cal.has_isotonic_fit and cal.zone_method == "none"
    assert cal.red_threshold == 0.0
    assert 0.0 < cal.min_similarity < 1.0, cal.min_similarity
    assert any("red zone" in n for n in cal.notes), cal.notes
    # the runtime leg: the retriever selects red_threshold as the
    # floor ONLY when a fit is attached — with the fit dropped the
    # RAW floor applies, and the unrelated pair's raw cosine (an
    # orthogonal pair, ~0) sits BELOW it: not admitted
    from capybase.memory.retriever import EmbeddingRetriever
    from capybase.memory.store import ExperienceStore
    from capybase.conflict_model import HistoricalExample
    from capybase.memory.store import Experience
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as td:
        store = ExperienceStore(pathlib.Path(td) / "x.jsonl")
        store.append(Experience(
            example=HistoricalExample(
                summary="s", base="fn alpha relate 1\n",
                current="fn alpha relate 1\n", replayed="fn alpha relate 1\n",
                resolved="x\n", source="seed", language="python"),
            outcome="accepted", language="python", path="a.py",
            retry_count=1))
        client = _DomainFakeClient()
        r = EmbeddingRetriever(
            store, client, min_similarity=cal.min_similarity,
            calibration=cal)
        hits = r.retrieve("fn alpha query 1", k=3)
        assert hits, "the RELATED example must surface under the raw floor"
        # the unrelated query stays out: its raw cosine is below the
        # measured floor (pre-fix, the 0.0 calibrated floor admitted
        # every non-negative calibrated score)
        misses = r.retrieve("omega other 1", k=3)
        assert misses == [], misses


def test_rr55_16_constant_endpoint_refuses_domain_top_floor():
    """RR55-16: the raw floor's DOMAIN-TOP mirror of RR35-20 — nothing
    refused `applied >= 1.0`. A constant-embedding endpoint (every
    text -> the same vector) makes every cosine exactly 1.0: no
    directional switch gap, the threshold is the medians' midpoint
    1.0, and min_similarity=1.0 shipped ok=True — the floor that
    rejects every realistic cosine (semantic RAG returns [] forever
    under a "calibrated" profile). Refused now: the default floor
    stands and the note names the degeneracy."""
    import capybase.embeddings_calibration as ec

    class _ConstantClient:
        def embed(self, texts):
            if isinstance(texts, str):
                texts = [texts]
            return [[0.7, 0.7] for _ in texts]

    cal = ec.calibrate_thresholds(_ConstantClient(), embeddings_model="embed")
    assert cal.ok is False
    assert cal.min_similarity == ec.DEFAULT_MIN_SIMILARITY
    assert any(">= 1.0" in n for n in cal.notes), cal.notes
    # the intact control: a real-separation client still ships a
    # measured floor inside the domain
    ok = ec.calibrate_thresholds(_DomainFakeClient(), embeddings_model="e")
    assert ok.ok and 0.0 < ok.min_similarity < 1.0


def test_rr55_15_intake_walls():
    """RR55-15 (the intake mirror of RR25-17's producer pairing): the
    envelope's two halves loaded INDEPENDENTLY, so any corrupt/
    partial/hand-edited half manufactured RR55-10's admission
    semantics at file intake — fit points with red_threshold 0.0
    (zones missing/null/non-dict, a NaN token, negative red — RR35-
    19's finite wall DEFAULTED them to 0.0, itself the degenerate
    value). The pair wall drops the fit (downgrade to the raw
    min_similarity floor); the zones wall to [0,1]; the points'
    cal-side wall drops out-of-domain points (a fabricated calibrated
    score of 5.0 driving admission)."""
    base = {"model": "m", "min_similarity": 0.49, "ok": True,
            "isotonic_points": [[0.1, 0.9], [0.9, 0.1]],
            "ks_separation": 0.5}
    # the corrupt-half family: fit dropped everywhere
    for env in (
        base,                                             # zones MISSING
        {**base, "zones": None},                          # zones null
        {**base, "zones": 7},                             # non-dict zones
        {**base, "zones": {"red": float("nan")}},         # NaN red
        {**base, "zones": {"red": -1.0}},                 # negative red
        {**base, "zones": {"red": 0.0}},                  # the degenerate itself
        {**base, "zones": {"red": 1.5}},                  # above the domain
    ):
        c = EmbeddingCalibration.from_dict(env)
        assert not c.has_isotonic_fit, env
        assert c.red_threshold == 0.0, env
        assert any("intake wall" in n for n in c.notes), env
        assert c.min_similarity == 0.49  # the raw floor survives
    # the zone clamp: a fit kept (red in (0,1]) with green outside
    c = EmbeddingCalibration.from_dict(
        {**base, "zones": {"red": 0.5, "green": 2.0, "amber": -3.0}})
    assert c.has_isotonic_fit
    assert c.green_threshold == 1.0 and c.amber_threshold == 0.0
    assert c.red_threshold == 0.5
    # the cal-side point wall: out-of-domain points dropped, the
    # conforming survivor kept
    c2 = EmbeddingCalibration.from_dict(
        {**base, "zones": {"red": 0.5},
         "isotonic_points": [[0.1, -5.0], [0.9, 5.0], [0.5, 0.5]]})
    assert c2.has_isotonic_fit and c2.isotonic_points == [(0.5, 0.5)]
    # the intact control loads untouched
    c3 = EmbeddingCalibration.from_dict(
        {**base, "zones": {"red": 0.5, "green": 0.9, "amber": 0.7}})
    assert c3.has_isotonic_fit and c3.red_threshold == 0.5


def test_rr55_18_the_two_floor_walls():
    """RR55-18: (a) RetrievalProfile.problems() blessed
    embedding_min_similarity=0.0 on a DEAD rationale (the calibrator
    never writes 0.0 post-RR35-20 — the degenerate-overlap refusal
    keeps the default; the measured-floor domain is (0.0, 1.0]); the
    most permissive value is flagged now. (b) MemoryConfig's field
    was a bare float: NaN loaded (silent RAG death — `s >= NaN` is
    all-False) and -1.0 loaded (admit-the-unrelated under a broken
    encoder); the [0,1]-finite wall rejects both."""
    from capybase.calibration_profile import RetrievalProfile
    from capybase.config import MemoryConfig
    assert RetrievalProfile(embedding_min_similarity=0.49).problems() == []
    flagged = RetrievalProfile(embedding_min_similarity=0.0).problems()
    assert flagged and "0.0" in flagged[0], flagged
    assert RetrievalProfile(embedding_min_similarity=1.5).problems()
    assert RetrievalProfile(
        embedding_min_similarity=float("nan")).problems()
    assert MemoryConfig().embedding_min_similarity == 0.35
    for good in (0.0, 0.35, 1.0):
        MemoryConfig(embedding_min_similarity=good)
    for bad in (float("nan"), float("inf"), -1.0, 1.5):
        with pytest.raises(Exception):
            MemoryConfig(embedding_min_similarity=bad)
