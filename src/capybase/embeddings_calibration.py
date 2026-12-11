"""Statistical calibration of the embedding-retrieval similarity floor.

Companion to :mod:`capybase.probes` (which probes whether the embeddings
*endpoint works*) and :mod:`capybase.calibration_profile` (which stores the
result). This module derives a model-specific ``min_similarity`` threshold from
the measured score distribution, replacing the 0.35 class-constant guess with a
statistically-grounded value.

Method (per the design: quantile-gap):
- Embed the corpus's ``(query, related, unrelated)`` triples.
- Compute cosine similarity for each related pair and each unrelated pair → two
  score distributions.
- The applied threshold is the midpoint of the LARGEST GAP between the related
  and unrelated sorted-score arrays — the natural "valley" separating the two
  classes. Robust to model scale (different embedding models produce different
  cosine magnitudes) and to corpus bias (it adapts to wherever the model places
  the separation, not an absolute number).
- Two reference estimates are also computed for the report:
  ``related_p10`` (10th percentile of related — conservative-keep) and
  ``unrelated_p90`` (90th percentile of unrelated — conservative-reject).

Never raises: a failed/unavailable endpoint yields a calibration with ``ok=False``
so the caller keeps the default floor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

from capybase.embeddings_corpus import probes
from capybase.memory.retriever import EmbeddingRetriever, _cosine
from capybase.stats import (
    huber_isotonic_fit,
    isotonic_fit,
    ks_stat,
    mad as _mad,
    MAD_TO_SIGMA as _MAD_TO_SIGMA,
    median as _median,
    percentile as _percentile,
)


# The default floor the EmbeddingRetriever ships with — used as the fallback
# when calibration can't run, and as the baseline the report compares against.
DEFAULT_MIN_SIMILARITY = EmbeddingRetriever.MIN_SIMILARITY

# Multiplier for the MAD-based zone thresholds: a zone boundary
# sits k robust-σ from the class median. k=2.5 ≈ the ~99% band under mild
# assumptions, balancing precision (green) against recall (red).
_ZONE_K = 2.5

# A fit residual exceeding this many robust-σ flags a (likely mislabeled) probe,
# triggering the Huber-loss refit.
_NOISE_OUTLIER_C = 1.345


@dataclass(frozen=True)
class ScoreDistribution:
    """Summary statistics of one class's measured similarity scores.

    The robust ``median``/``mad`` are recorded alongside the
    classic min/max/mean so drift detection can compare distributions on
    robust statistics and the report can show dispersion that ignores outliers.
    """

    count: int
    minimum: float
    maximum: float
    mean: float
    median: float = 0.0
    mad: float = 0.0

    def to_dict(self) -> dict:
        return {
            "count": self.count,
            "min": round(self.minimum, 4),
            "max": round(self.maximum, 4),
            "mean": round(self.mean, 4),
            "median": round(self.median, 4),
            "mad": round(self.mad, 4),
        }


@dataclass(frozen=True)
class EmbeddingCalibration:
    """The result of a calibration run.

    ``min_similarity`` is the RAW-cosine floor — the retriever applies it
    only when no isotonic fit is attached (the pre-calibration meaning,
    unchanged). With a fit attached, the retriever instead filters the
    CALIBRATED scores against ``red_threshold`` (derived on the calibrated
    scale below): two different scales, not aliases — a fit changes which
    field the floor comes from, and the two are never kept equal.
    ``quantile_gap`` / ``related_p10`` / ``unrelated_p90``
    are the three estimates; the report shows all three for transparency.

    ``isotonic_points`` is the fitted score-calibration transform:
    a monotone stepwise map from raw cosine to a model-agnostic calibrated scale,
    stored as ``(raw, calibrated)`` breakpoints. The three-zone thresholds
    (``green``/``amber``/``red``, are derived on that calibrated
    scale — green/amber are advisory (journaled), red is the hard filter floor.

    ``related`` and ``unrelated`` are the measured score distributions. ``ok`` is
    False when the endpoint was unreachable or produced no valid scores (caller
    keeps the default floor).
    """

    model: str
    min_similarity: float
    quantile_gap: float
    related_p10: float
    unrelated_p90: float
    related: ScoreDistribution
    unrelated: ScoreDistribution
    ok: bool
    probed_at: str
    notes: list[str] = field(default_factory=list)
    # Score-calibration transform + three-zone thresholds.
    # Empty when calibration fell back to quantile-gap-only (older profiles load
    # with these defaults — backward-compatible).
    isotonic_points: list[tuple[float, float]] = field(default_factory=list)
    green_threshold: float = 0.0
    amber_threshold: float = 0.0
    red_threshold: float = 0.0
    # KS separation on the calibrated scale: 1.0 = classes fully separated, 0.0
    # = identical. A fit-quality signal for the report.
    ks_separation: float = 0.0
    # Robust-estimator provenance. ``fit_loss`` records
    # whether the isotonic transform used L2 (default) or Huber (selected when
    # label noise was detected). ``zone_method`` records whether the zones used
    # MAD (default, robust) or fell back to percentile (MAD=0 degeneracy).
    # ``related_mad``/``unrelated_mad`` expose the robust scales for drift.
    fit_loss: str = "l2"
    zone_method: str = "mad"
    related_mad: float = 0.0
    unrelated_mad: float = 0.0

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "min_similarity": round(self.min_similarity, 4),
            "estimates": {
                "quantile_gap": round(self.quantile_gap, 4),
                "related_p10": round(self.related_p10, 4),
                "unrelated_p90": round(self.unrelated_p90, 4),
            },
            "related": self.related.to_dict(),
            "unrelated": self.unrelated.to_dict(),
            "ok": self.ok,
            "probed_at": self.probed_at,
            "notes": list(self.notes),
            # The fitted score-calibration transform.
            "isotonic_points": [
                [round(r, 4), round(c, 4)] for r, c in self.isotonic_points
            ],
            # Three-zone thresholds on the calibrated scale.
            "zones": {
                "green": round(self.green_threshold, 4),
                "amber": round(self.amber_threshold, 4),
                "red": round(self.red_threshold, 4),
            },
            "ks_separation": round(self.ks_separation, 4),
            # Robust-estimator provenance.
            "fit_loss": self.fit_loss,
            "zone_method": self.zone_method,
            "related_mad": round(self.related_mad, 4),
            "unrelated_mad": round(self.unrelated_mad, 4),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "EmbeddingCalibration":
        """Reconstruct from a serialized envelope (``to_dict`` round-trip).

        Tolerant: missing/additive keys default gracefully so older envelopes
        (pre-isotonic) still load. ``isotonic_points`` may be stored as a list
        of ``[raw, cal]`` pairs (JSON has no tuples).
        """
        if not isinstance(d, dict):
            return _failed("", ["calibration envelope must be a "
                                "JSON object"])
        estimates = d.get("estimates") \
            if isinstance(d.get("estimates"), dict) else {}
        zones = d.get("zones") \
            if isinstance(d.get("zones"), dict) else {}
        raw_pts = d.get("isotonic_points") \
            if isinstance(d.get("isotonic_points"), (list, tuple)) \
            else []
        # Accept either tuple/list pairs; coerce to (float, float).
        # RR25-17: a pair must BE a 2-element sequence of finite
        # numbers — a 2-char string indexed as ("1", "2") and a NaN
        # breakpoint both rode in (NaN breaks every zone comparison)
        iso_pts: list[tuple[float, float]] = []
        for pair in raw_pts:
            if not isinstance(pair, (list, tuple)) \
                    or len(pair) != 2:
                continue
            if isinstance(pair[0], bool) or isinstance(pair[1], bool):
                continue
            try:
                r_val, c_val = float(pair[0]), float(pair[1])
            except (TypeError, ValueError):
                continue
            if math.isfinite(r_val) and math.isfinite(c_val):
                # RR55-15: the points' CAL side must be in [0, 1] —
                # out-of-domain points ([[0.1,-5.0],[0.9,5.0]]) loaded
                # and fabricated calibrated scores of 5.0, driving
                # admission at runtime. A point outside the calibrated
                # scale is dropped; if none survive, there is no fit.
                if 0.0 <= c_val <= 1.0:
                    iso_pts.append((r_val, c_val))
        # RR25-17: pre-robust envelopes store mad inside the nested
        # distribution dicts — without the fallback the loaded
        # baseline read MAD 0 and every comparison fired a false
        # "dispersion emerged" drift alarm
        related = _distribution_from_dict(
            d.get("related") if isinstance(d.get("related"), dict)
            else None)
        unrelated = _distribution_from_dict(
            d.get("unrelated") if isinstance(d.get("unrelated"), dict)
            else None)
        # RR25-17: ok is a BOOLEAN — bool("false") is True
        raw_ok = d.get("ok", False)
        notes_raw = d.get("notes", [])
        # RR35-19 (RF-717): the finite wall at EVERY envelope seat —
        # RR25-17 walled the isotonic points only; the eleven bare
        # float() seats admitted NaN (json.loads parses the bare
        # token) and the string "nan": a NaN red_threshold — the
        # RUNTIME RETRIEVAL FLOOR — loaded ok=True and `s >= NaN` is
        # False for every candidate, so semantic retrieval returned
        # [] forever while staying selected (the BM25 fallback needs
        # an exception; nothing raised). Non-finite input becomes the
        # documented default.
        from capybase.numeric import finite_float
        _red = finite_float(zones.get("red"), 0.0)
        # RR55-15 (the intake mirror of RR25-17's producer pairing):
        # the envelope's two halves loaded INDEPENDENTLY, so a
        # corrupt/partial/hand-edited half yielded exactly the
        # degenerate pairing the producer refuses to write — fit
        # points present with red_threshold 0.0 (RR35-19's finite
        # wall defaulted a missing/corrupt red to 0.0, itself the
        # degenerate value): floor = red = 0.0 admits everything at
        # runtime, no calibrate run needed. A fit may only ship with
        # 0.0 < red <= 1.0; anything else drops the fit (downgrade to
        # the raw min_similarity floor) AND the calibrated-scale zones
        # (the "no fit, no zones" law).
        if iso_pts and not (0.0 < _red <= 1.0):
            iso_pts = []
            zones = {}
            _red = 0.0
            if isinstance(notes_raw, (list, tuple)):
                notes_raw = list(notes_raw) + [
                    "intake wall: isotonic fit present but red_threshold "
                    "is outside (0, 1] — fit dropped, the raw "
                    "min_similarity floor applies"]
        return cls(
            model=str(d.get("model", "")),
            min_similarity=finite_float(
                d.get("min_similarity"), DEFAULT_MIN_SIMILARITY),
            quantile_gap=finite_float(
                estimates.get("quantile_gap"), DEFAULT_MIN_SIMILARITY),
            related_p10=finite_float(
                estimates.get("related_p10"), DEFAULT_MIN_SIMILARITY),
            unrelated_p90=finite_float(
                estimates.get("unrelated_p90"), DEFAULT_MIN_SIMILARITY),
            related=related,
            unrelated=unrelated,
            ok=raw_ok is True,
            probed_at=str(d.get("probed_at", "")),
            notes=list(notes_raw) if isinstance(notes_raw, (list, tuple)) else [],
            isotonic_points=iso_pts,
            # RR55-15: the zone values wall to [0, 1] (the calibrated
            # scale's domain)
            green_threshold=max(0.0, min(1.0, finite_float(
                zones.get("green"), 0.0))),
            amber_threshold=max(0.0, min(1.0, finite_float(
                zones.get("amber"), 0.0))),
            red_threshold=max(0.0, min(1.0, _red)),
            ks_separation=finite_float(d.get("ks_separation"), 0.0),
            fit_loss=str(d.get("fit_loss", "l2") or "l2"),
            zone_method=str(d.get("zone_method", "mad") or "mad"),
            related_mad=finite_float(
                d.get("related_mad", 0.0) or related.mad or 0.0, 0.0),
            unrelated_mad=finite_float(
                d.get("unrelated_mad", 0.0) or unrelated.mad or 0.0, 0.0),
        )

    @property
    def has_isotonic_fit(self) -> bool:
        """True when an isotonic score-calibration transform was fit."""
        return bool(self.isotonic_points)

    def calibrated_score(self, raw: float) -> float:
        """Apply the isotonic transform to a raw cosine.

        Returns ``raw`` unchanged when no fit exists (degrades to identity, so
        the floor is evaluated on the raw scale exactly as before isotonic).
        """
        if not self.has_isotonic_fit:
            return raw
        return _apply_isotonic(self.isotonic_points, raw)


# ``_percentile`` is imported from :mod:`capybase.stats` (shared numerics).


def _largest_gap_threshold(related: list[float], unrelated: list[float]) -> float:
    """The midpoint of the largest separation between the two score distributions.

    A good embedding model places related pairs high and unrelated pairs low,
    ideally with empty space between them. This finds the largest gap in the
    merged sorted score sequence that separates the two classes — the natural
    decision boundary. Robust to scale and to a few outliers (it looks for the
    widest *class-switching* gap, not a single adjacency).

    Algorithm: merge and sort all scores with their class tag. Walk the
    sequence; a valid boundary is a DIRECTIONAL class switch —
    unrelated(low) → related(high) (RR19-50: an inverted r→u switch is an
    outlier boundary, never a threshold). The LARGEST such gap is where the two
    distributions are most separated — the threshold goes at its midpoint. If the
    classes are well-separated, this is the empty space between them; if they
    overlap heavily, the gaps shrink (correctly signaling a weak model).
    """
    if not related or not unrelated:
        if related:
            return _percentile(sorted(related), 50)
        if unrelated:
            return _percentile(sorted(unrelated), 50)
        return DEFAULT_MIN_SIMILARITY
    merged = [(s, "r") for s in related] + [(s, "u") for s in unrelated]
    merged.sort(key=lambda t: t[0])
    best_gap = 0.0
    # Default: midpoint of the two medians (a reasonable cut when no switch-gap).
    best_mid = (_percentile(sorted(related), 50) + _percentile(sorted(unrelated), 50)) / 2.0
    for i in range(len(merged) - 1):
        lo_val, lo_tag = merged[i]
        hi_val, hi_tag = merged[i + 1]
        # RR19-50: the boundary is DIRECTIONAL — only an
        # unrelated(LOW) → related(HIGH) switch can host the threshold
        # ('below = unrelated, above = related'). An inverted r→u
        # switch (an isolated related outlier below the unrelated
        # cluster) used to win the largest-gap contest and place the
        # threshold BELOW the unrelated scores — accepting unrelated
        # pairs into retrieval and rejecting legitimate matches.
        if lo_tag == "u" and hi_tag == "r":  # the valid boundary
            gap = hi_val - lo_val
            if gap > best_gap:
                best_gap = gap
                best_mid = (lo_val + hi_val) / 2.0
    return best_mid


def _distribution(scores: list[float]) -> ScoreDistribution:
    if not scores:
        return ScoreDistribution(0, 0.0, 0.0, 0.0)
    return ScoreDistribution(
        count=len(scores),
        minimum=min(scores),
        maximum=max(scores),
        mean=sum(scores) / len(scores),
        median=_median(scores),
        mad=_mad(scores),
    )


def _distribution_from_dict(d: dict | None) -> ScoreDistribution:
    """Reconstruct a ScoreDistribution from its serialized form (tolerant).

    Older envelopes (pre-robust) omit median/mad — they default to 0.0.
    """
    if not d:
        return ScoreDistribution(0, 0.0, 0.0, 0.0)
    # RR38-11: the finite wall at EVERY envelope seat — the nested
    # distributions ARE envelope seats (written by the same to_dict);
    # bare float() admitted NaN/Infinity and the string "nan" past
    # the (TypeError, ValueError) net: a NaN median loaded ok=True,
    # every median shift read NaN (abs(NaN) > k is False — the drift
    # gate silently neutered exactly when the baseline was corrupt),
    # and to_dict carried the bare nan into the save, which crashed
    # after computing everything.
    from capybase.numeric import finite_float
    try:
        return ScoreDistribution(
            count=int(d.get("count", 0)),
            minimum=finite_float(d.get("min"), 0.0),
            maximum=finite_float(d.get("max"), 0.0),
            mean=finite_float(d.get("mean"), 0.0),
            median=finite_float(d.get("median"), 0.0),
            mad=finite_float(d.get("mad"), 0.0),
        )
    except (TypeError, ValueError):
        return ScoreDistribution(0, 0.0, 0.0, 0.0)


def _apply_isotonic(points: list[tuple[float, float]], x: float) -> float:
    """Evaluate a serialized isotonic transform (its breakpoints) at ``x``.

    A thin wrapper that rebuilds the callable from the stored breakpoints and
    applies it. Constant extrapolation outside the fitted range (matches
    :func:`capybase.stats.isotonic_fit`).
    """
    if not points:
        return x
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return isotonic_fit(xs, ys)(x)


def calibrate_thresholds(
    client: object,
    embeddings_model: str = "",
) -> EmbeddingCalibration:
    """Derive a model-specific ``min_similarity`` from the corpus score distribution.

    ``client`` is an :class:`~capybase.memory.embeddings.EmbeddingsClient` (the
    ``embed`` method); ``embeddings_model`` is recorded in the envelope for
    traceability. Never raises — a failed endpoint yields ``ok=False`` with the
    default floor so the caller keeps working.
    """
    corpus = probes()
    notes: list[str] = []
    # Collect all texts to embed in one batch (queries + related + unrelated).
    texts: list[str] = []
    index_map: list[tuple[int, str]] = []  # (corpus_index, role)
    for i, p in enumerate(corpus):
        texts.append(p.query)
        index_map.append((i, "query"))
        texts.append(p.related)
        index_map.append((i, "related"))
        texts.append(p.unrelated)
        index_map.append((i, "unrelated"))

    try:
        vectors = client.embed(texts)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - unreachable endpoint → keep default
        notes.append(f"embeddings request failed: {exc}")
        return _failed(embeddings_model, notes)

    if not vectors or len(vectors) != len(texts):
        notes.append(
            f"embeddings count mismatch: requested {len(texts)}, got "
            f"{len(vectors) if vectors else 0}"
        )
        return _failed(embeddings_model, notes)

    # Group vectors by (corpus_index, role).
    vec_by_role: dict[tuple[int, str], list[float]] = {}
    for vec, (i, role) in zip(vectors, index_map):
        vec_by_role[(i, role)] = vec

    # Compute per-probe cosine similarities.
    related_scores: list[float] = []
    unrelated_scores: list[float] = []
    for i, _ in enumerate(corpus):
        q = vec_by_role.get((i, "query"))
        r = vec_by_role.get((i, "related"))
        u = vec_by_role.get((i, "unrelated"))
        if q is None or r is None or u is None:
            continue
        related_scores.append(_cosine(q, r))
        unrelated_scores.append(_cosine(q, u))

    if not related_scores or not unrelated_scores:
        notes.append("no valid similarity pairs produced from the corpus")
        return _failed(embeddings_model, notes)

    related_sorted = sorted(related_scores)
    unrelated_sorted = sorted(unrelated_scores)
    gap_threshold = _largest_gap_threshold(related_scores, unrelated_scores)
    related_p10 = _percentile(related_sorted, 10)
    unrelated_p90 = _percentile(unrelated_sorted, 90)

    # The applied threshold is the quantile-gap estimate. Clamp to [0, 1]; if the
    # distributions badly overlap (gap < 0), fall back to the more conservative
    # of the two reference estimates so we don't admit noise. This stays on the
    # RAW scale — the meaning of ``min_similarity`` is unchanged from before the
    # isotonic work, so existing retrievers/tests keep working byte-identically.
    applied = max(0.0, min(1.0, gap_threshold))
    if applied <= 0.0:
        # Distributions overlap entirely — use the stricter of the two references
        # (highest unrelated score is the safe cut when there's no clear gap).
        applied = max(unrelated_p90, 0.0)
        notes.append(
            "related/unrelated distributions overlap; using unrelated_p90 as a "
            "conservative floor (this model may be too weak for reliable RAG)"
        )
        # RR35-20: when the fallback ALSO lands <= 0.0 (degenerate
        # all-zero scores), the floor becomes "admit everything with
        # a non-negative cosine" — the most PERMISSIVE value in the
        # domain, persisted ok=True — strictly worse than the 0.35
        # default the documented contract says a failed calibration
        # keeps. Refuse: the caller keeps the default floor.
        if applied <= 0.0:
            notes.append(
                "degenerate overlap: the conservative fallback floor is "
                "<= 0.0 — refusing to persist a permissive floor; the "
                "default min_similarity is kept"
            )
            return _failed(embeddings_model, notes)
    # RR55-16: the raw floor's DOMAIN-TOP mirror of RR35-20 — nothing
    # refused ``applied >= 1.0``. A constant-embedding endpoint (every
    # text -> the same vector) makes every cosine exactly 1.0: no
    # directional switch gap fires, the threshold is the medians'
    # midpoint = 1.0, and ``min_similarity=1.0`` ships ok=True — the
    # floor that rejects every realistic cosine at runtime (semantic
    # RAG returns [] forever under a "calibrated" profile; the
    # near-degenerate neighborhood ~0.9995 carries the same
    # semantics). The most EXTREME value in the domain, persisted
    # ok=True, strictly worse than the documented default — refuse.
    if applied >= 1.0:
        notes.append(
            "degenerate separation: the raw floor is >= 1.0 (every "
            "measured cosine at the domain top — a constant-embedding "
            "endpoint); refusing to persist a reject-all floor; the "
            "default min_similarity is kept"
        )
        return _failed(embeddings_model, notes)

    # Score calibration: fit an isotonic transform mapping raw
    # cosines onto a model-agnostic [0,1] scale, then derive three-zone
    # thresholds on that calibrated scale. This is ADDITIVE to the
    # raw-scale floor above — ``min_similarity`` keeps its old meaning, and the
    # zones/isotonic transform are the new, richer capability. The fit needs both
    # classes non-empty (guaranteed here: we returned _failed above otherwise).
    iso_points: list[tuple[float, float]] = []
    green_t = amber_t = red_t = 0.0
    ks_sep = 0.0
    fit_loss = "l2"
    zone_method = "mad"
    try:
        fit_xs = related_scores + unrelated_scores
        fit_ys = [1.0] * len(related_scores) + [0.0] * len(unrelated_scores)
        # First the L2 (squared-loss) isotonic fit.
        cal_f = isotonic_fit(fit_xs, fit_ys)
        # Label-noise detection: if any probe's L2 residual is a
        # robust outlier (> _NOISE_OUTLIER_C robust-σ), refit under Huber loss so
        # the mislabeled probe has bounded influence on the curve.
        l2_pts = list(getattr(cal_f, "isotonic_points", []))
        if l2_pts:
            l2_fitted = [cal_f(x) for x in fit_xs]
            residuals = [fit_ys[i] - l2_fitted[i] for i in range(len(fit_xs))]
            from capybase.stats import mad_scaled

            resid_scale = mad_scaled(residuals)
            if resid_scale > 0 and any(
                abs(r) > _NOISE_OUTLIER_C * resid_scale for r in residuals
            ):
                cal_f = huber_isotonic_fit(fit_xs, fit_ys)
                fit_loss = "huber"
                # RR55-12: name the probe(s) — the note was anonymous,
                # which left the corpus's ``label`` field unread (the
                # dataclass docstring promised "a short tag for the
                # report"). Scores ride corpus order; naming is only
                # safe when every probe produced its pair (a skipped
                # probe would shift the mapping and misname).
                _in_sync = len(related_scores) == len(corpus)
                _noisy = sorted({
                    corpus[i if i < len(related_scores)
                           else i - len(related_scores)].label
                    for i, r in enumerate(residuals)
                    if abs(r) > _NOISE_OUTLIER_C * resid_scale
                }) if _in_sync else []
                notes.append(
                    "label noise detected (large isotonic residual"
                    + (f" at probe(s) {_noisy}" if _noisy else "")
                    + "); refit under "
                    "Huber loss for bounded-influence calibration"
                )
        iso_points = list(getattr(cal_f, "isotonic_points", []))
        if iso_points:
            cal_related = [cal_f(s) for s in related_scores]
            cal_unrelated = [cal_f(s) for s in unrelated_scores]
            # Zone derivation on the calibrated scale (related -> ~1.0, unrelated
            # -> ~0.0). MAD-based thresholds: a zone boundary
            # sits k·MAD from the class median — robust (50% breakdown) so a few
            # outliers don't move it. Falls back to percentile zones when MAD=0
            # (degenerate, e.g. a constant-vector model).
            mad_rel = _mad(cal_related)
            mad_unrel = _mad(cal_unrelated)
            if mad_rel > 0 and mad_unrel > 0:
                med_rel = _median(cal_related)
                med_unrel = _median(cal_unrelated)
                # RR19-62: green is the LOWER edge of the RELATED cluster
                # (everything above it is high-confidence related) and
                # red the UPPER edge of the UNRELATED cluster (everything
                # below it is confidently rejected). The old assignment
                # crossed them — green rode the UNRELATED median (~0 on a
                # well-separated model, so any noise scored 'green') and
                # red the RELATED median (~1, rejecting genuine matches)
                # — the inversion grew with model quality (the mediocre
                # fixture masked it; the well-separated case, the one the
                # zones exist for, inverted fully).
                green_t = med_rel - _ZONE_K * mad_rel
                red_t = med_unrel + _ZONE_K * mad_unrel
                amber_t = (green_t + red_t) / 2.0
                zone_method = "mad"
            else:
                # MAD=0 degeneracy: fall back to percentile zones (the
                # same RR19-62 semantics — green from the RELATED low
                # tail, red from the UNRELATED high tail).
                green_t = _percentile(sorted(cal_related), 5)
                red_t = _percentile(sorted(cal_unrelated), 95)
                amber_t = (green_t + red_t) / 2.0
                zone_method = "percentile"
            if green_t < red_t:
                # RR19-62: the calibrated classes OVERLAP (a weak model) —
                # there is no clean band. The zone invariant downstream
                # code relies on (green >= amber >= red) is enforced by
                # collapsing all three to one boundary: everything is
                # borderline, nothing autonomously green, nothing
                # auto-rejected. (The old crossed formula happened to
                # order on mid-scale models by accident of distribution.)
                green_t = red_t = amber_t = (green_t + red_t) / 2.0
            if red_t <= 0.0:
                # RR55-10: the calibrated-scale refusal RR35-20's raw
                # arm has — a cleanly-separating model maps the
                # unrelated class to the isotonic floor constant (every
                # calibrated unrelated score exactly 0.0), so the
                # percentile arm's red zone lands AT 0.0 with the fit
                # surviving and the envelope persisting ok=True; at
                # runtime the retriever selects red_threshold as the
                # floor and `s >= 0.0` admits EVERYTHING — the corpus's
                # own UNRELATED example rides as few-shot. Clamping to
                # the unrelated class's max is useless at this
                # degeneracy (the max IS the 0.0 constant): drop the
                # fit and keep the RAW quantile-gap floor — the ks_sep
                # path's own law, one branch up.
                iso_points = []
                green_t = amber_t = red_t = 0.0
                zone_method = "none"
                notes.append(
                    "calibrated red zone is <= 0.0 (the unrelated class "
                    "maps to the isotonic floor constant — no usable "
                    "calibrated floor exists); keeping the raw "
                    "quantile-gap floor only"
                )
            ks_sep = ks_stat(sorted(cal_related), sorted(cal_unrelated))
            if ks_sep <= 0.0:
                # No calibrated separation either — drop the fit, keep raw floor.
                iso_points = []
                # RR25-17: the zones were derived on the CALIBRATED
                # scale; with the fit dropped, calibrated_score()
                # returns RAW cosines and any surviving zone values
                # would judge raw scores against calibrated numbers
                green_t = amber_t = red_t = 0.0
                zone_method = "none"
                notes.append(
                    "isotonic fit produced no class separation on the calibrated "
                    "scale; keeping the raw quantile-gap floor only"
                )
    except Exception as exc:  # noqa: BLE001 - calibration is best-effort
        notes.append(f"isotonic fit failed ({exc}); keeping the raw floor only")
        iso_points = []
        # RR25-17: same law — no fit, no calibrated-scale zones
        green_t = amber_t = red_t = 0.0
        zone_method = "none"

    return EmbeddingCalibration(
        model=embeddings_model,
        min_similarity=applied,
        quantile_gap=gap_threshold,
        related_p10=related_p10,
        unrelated_p90=unrelated_p90,
        related=_distribution(related_scores),
        unrelated=_distribution(unrelated_scores),
        ok=True,
        probed_at=datetime.now(timezone.utc).isoformat(),
        notes=notes,
        isotonic_points=iso_points,
        green_threshold=green_t,
        amber_threshold=amber_t,
        red_threshold=red_t,
        ks_separation=ks_sep,
        fit_loss=fit_loss,
        zone_method=zone_method,
        related_mad=_mad(related_scores) if related_scores else 0.0,
        unrelated_mad=_mad(unrelated_scores) if unrelated_scores else 0.0,
    )


def _failed(model: str, notes: list[str]) -> EmbeddingCalibration:
    """A calibration result for an unreachable/failed endpoint (keeps the default)."""
    empty = ScoreDistribution(0, 0.0, 0.0, 0.0)
    return EmbeddingCalibration(
        model=model,
        min_similarity=DEFAULT_MIN_SIMILARITY,
        quantile_gap=DEFAULT_MIN_SIMILARITY,
        related_p10=DEFAULT_MIN_SIMILARITY,
        unrelated_p90=DEFAULT_MIN_SIMILARITY,
        related=empty,
        unrelated=empty,
        ok=False,
        probed_at=datetime.now(timezone.utc).isoformat(),
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Offline drift detection — compare a new calibration against the
# stored baseline. Pure summary-statistic comparison (no raw scores persisted).
# ---------------------------------------------------------------------------

# Drift thresholds (conservative — drift is advisory, never blocks a write).
# A median shift is "large" relative to the baseline's own robust spread.
_MEDIAN_SHIFT_K = 2.0
# The envelope persists RAW MADs (summary statistics, not score lists), so
# the location yardstick scales the stored MAD to a σ estimate — with the
# normal-consistency factor stats owns (MAD_TO_SIGMA, imported above; the
# constant stats.mad_scaled multiplies by).
# A scale (MAD) change outside this ratio band signals dispersion drift.
_MAD_RATIO_BAND = (0.5, 2.0)
# A KS-separation swing larger than this flags a class-separation change.
_KS_DELTA = 0.15


@dataclass(frozen=True)
class DriftReport:
    """The result of comparing a new calibration against the stored baseline.

    Offline-only: computed at calibrate-embeddings time against the
    previous run's envelope. ``drifted`` is advisory — it never blocks writing the
    new calibration; it surfaces that the model's score behavior changed enough
    to warrant attention (the floor/zones the retriever now uses may differ).
    """

    drifted: bool
    reasons: list[str] = field(default_factory=list)
    # Median shift (current − baseline): a plain difference of medians,
    # in raw-cosine units — the stored distributions are built from the
    # raw cosines; only the KS statistic below is calibrated.
    related_median_shift: float = 0.0
    unrelated_median_shift: float = 0.0
    # MAD ratio (current/baseline): 1.0 = no dispersion change.
    related_mad_ratio: float = 1.0
    unrelated_mad_ratio: float = 1.0
    # KS-separation change (current - baseline): positive = better separated.
    ks_separation_delta: float = 0.0

    def to_dict(self) -> dict:
        # RR38-11: the RR35-25 isfinite->None wall extends to the
        # three SHIFT fields — round(nan, 4) is nan and the strict
        # save rejects the whole file for one corrupt input.
        return {
            "drifted": self.drifted,
            "reasons": list(self.reasons),
            "related_median_shift": (
                round(self.related_median_shift, 4)
                if math.isfinite(self.related_median_shift) else None),
            "unrelated_median_shift": (
                round(self.unrelated_median_shift, 4)
                if math.isfinite(self.unrelated_median_shift) else None),
            # RR35-25: a non-finite ratio (baseline MAD 0, current
            # nonzero — _mad_ratio's anticipated inf) serializes as
            # None, never a bare Infinity token the strict consumer
            # rejects the whole file for.
            "related_mad_ratio": (
                round(self.related_mad_ratio, 4)
                if math.isfinite(self.related_mad_ratio) else None),
            "unrelated_mad_ratio": (
                round(self.unrelated_mad_ratio, 4)
                if math.isfinite(self.unrelated_mad_ratio) else None),
            "ks_separation_delta": (
                round(self.ks_separation_delta, 4)
                if math.isfinite(self.ks_separation_delta) else None),
        }


def _mad_ratio(current: float, baseline: float) -> float:
    """Safe MAD ratio (current/baseline); 1.0 when baseline is zero/absent."""
    if baseline <= 0:
        return 1.0 if current <= 0 else float("inf")
    return current / baseline


def _median_shift(current: ScoreDistribution, baseline: ScoreDistribution) -> float:
    """Signed median shift (current − baseline) between two distributions
    (0.0 if either is empty)."""
    if current.count == 0 or baseline.count == 0:
        return 0.0
    return current.median - baseline.median


def compare_calibration(
    current: "EmbeddingCalibration", baseline: "EmbeddingCalibration"
) -> DriftReport:
    """Compare a new calibration against the stored baseline.

    Uses summary statistics (median/MAD/KS-separation) — the envelope persists
    these, not raw score lists, to avoid bloat. A drift signal fires when the
    related/unrelated distributions' location or dispersion moved meaningfully,
    or the class separation changed. Pure advisory; never raises (a degenerate
    baseline yields ``drifted=False`` with empty reasons).
    """
    # RR22-40: a FAILED probe (ok=False — 503, timeout, credentials)
    # carries degenerate zeros, and the statistics then manufactured a
    # full drift alarm (KS -0.8, MAD ratios 0.0) out of a transient
    # outage — the docstring's own degenerate contract, now enforced
    # for BOTH sides.
    if not current.ok or not baseline.ok:
        return DriftReport(drifted=False, reasons=[])
    reasons: list[str] = []
    rel_shift = _median_shift(current.related, baseline.related)
    unrel_shift = _median_shift(current.unrelated, baseline.unrelated)
    rel_ratio = _mad_ratio(current.related_mad, baseline.related_mad)
    unrel_ratio = _mad_ratio(current.unrelated_mad, baseline.unrelated_mad)
    ks_delta = current.ks_separation - baseline.ks_separation

    # Location drift: a median shift beyond k·(baseline robust spread). The
    # baseline's own MAD, scaled to σ, is the yardstick — stats.mad_scaled's
    # normal-consistency factor (the stored summary is a RAW MAD; the old
    # 1.345 here was the Huber tuning constant standing where the σ-scaling
    # belongs, firing ~9% tighter than this comment's own contract).
    for name, shift, base_mad in (
        ("related", rel_shift, baseline.related_mad),
        ("unrelated", unrel_shift, baseline.unrelated_mad),
    ):
        yardstick = max(base_mad * _MAD_TO_SIGMA, 1e-3)
        if abs(shift) > _MEDIAN_SHIFT_K * yardstick:
            reasons.append(
                f"{name} score median shifted {shift:+.3f} (> {_MEDIAN_SHIFT_K}·"
                f"baseline-σ {yardstick:.3f})"
            )

    # Dispersion drift: MAD ratio outside the band.
    lo, hi = _MAD_RATIO_BAND
    for name, ratio in (("related", rel_ratio), ("unrelated", unrel_ratio)):
        if ratio != float("inf") and (ratio < lo or ratio > hi):
            reasons.append(
                f"{name} score dispersion changed (MAD ratio {ratio:.2f} outside "
                f"[{lo}, {hi}])"
            )
        elif ratio == float("inf"):
            reasons.append(f"{name} score dispersion emerged (baseline MAD was 0)")

    # Separation drift: KS-separation swing.
    if abs(ks_delta) > _KS_DELTA:
        direction = "improved" if ks_delta > 0 else "degraded"
        reasons.append(
            f"class separation {direction} (KS Δ {ks_delta:+.3f}, > ±{_KS_DELTA})"
        )

    return DriftReport(
        drifted=bool(reasons),
        reasons=reasons,
        related_median_shift=rel_shift,
        unrelated_median_shift=unrel_shift,
        related_mad_ratio=rel_ratio,
        unrelated_mad_ratio=unrel_ratio,
        ks_separation_delta=ks_delta,
    )
