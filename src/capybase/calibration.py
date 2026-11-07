"""Calibrated risk routing: a learned threshold over validator features.

The MVP ``RiskEngine`` is a hand-tuned rules function. Once enough labeled
outcomes accumulate in the experience store, a lightweight classifier can
predict the probability a merge will fail and override the accept/escalate
boundary with a calibrated threshold. This module provides:

- ``CalibrationDataset``: builds a (features, label) table from the store,
  where the label is whether the merge was eventually rejected/escalated.
- ``CalibratedRiskEngine``: a drop-in replacement for ``RiskEngine`` producing
  the same ``RiskDecision`` shape (the orchestrator reads only ``action``).
  It delegates to the rules engine for technical-failure routing but, when a
  fitted model is present, overrides the accept/escalate boundary on passing
  candidates using a logistic regression on the features.

The fitted model is a tiny JSON (coefficients + intercept + threshold), so
inference is a pure-Python dot-product — no ML framework needed at runtime.
Fitting uses ``scikit-learn`` but only in the offline ``fit_calibration``
script (an optional dep), not in the runtime path.
"""

from __future__ import annotations

import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from capybase.conflict_model import RiskDecision, VerificationResult
from capybase.memory.store import Experience, ExperienceStore
from capybase.risk import RiskEngine
from capybase.stats import sigmoid


def _open_unit_float(section: str, key: str, value) -> float:
    """RR38-74 (RF-770): the RANGE wall at the model-loader intakes —
    the sibling seats range-check their thresholds; a persisted
    out-of-range scalar silently disabled or force-fired the
    accept/escalate boundary (alpha = -1 made the gate always-False
    while calibration.enabled said active; 5.0 escalated 100%).
    Both gates compare a probability in (0, 1) STRICTLY (conformal:
    p < alpha; logistic: proba >= threshold), so the ENDPOINTS are
    the same disease: alpha 0 never escalates and 1 escalates almost
    everything; threshold 0 escalates everything and 1 never does.
    The domain is the OPEN interval (the fitter's grid is 0.05-0.95)."""
    from capybase.calibration_profile import _float_value
    v = _float_value(section, key, value)
    if not 0.0 < v < 1.0:
        raise ValueError(
            f"{section}.{key} must lie in (0, 1), got {value!r}")
    return v



# The canonical feature vector used for calibration. These keys come from
# VerificationResult.features; we extract a fixed-order vector so the model's
# coefficients are stable. Missing features default to 0.
_FEATURE_KEYS: tuple[str, ...] = (
    # --- validator-derived (Phase A + Phase B) ---
    "markers_remaining",
    "whole_file_markers_remaining",
    "splice_scope_ok",
    "copied_one_side",
    "copied_current_side",
    "copied_replayed_side",
    "dropped_a_side",
    "dropped_current_additions",
    "dropped_replayed_additions",
    "dropped_referenced_symbol",
    "dropped_symbol_count",
    "model_needs_human",
    "syntax_passed",
    "ast_preserved",
    "lsp_error_count",
    "lsp_new_error_count",
    "hard_failure_count",
    "warning_count",
    # --- resolution-process signals (captured at record time) ---
    # These are the cheap, deterministic "epistemic uncertainty" features the
    # system already computes (consensus disagreement, difficulty, conflict
    # complexity, candidate confidence, retry cost). They are merged into the
    # recorded features dict by the orchestrator before each Experience is
    # stored, so the calibration model can learn that, e.g., a high-entropy
    # consensus or a multi-hunk conflict predicts failure even when the
    # validator hard-checks pass. Old stored models carry their own
    # (shorter) feature_keys, so adding keys here never breaks a loaded model.
    "consensus_entropy",
    "consensus_agreement",
    "consensus_cluster_count",
    "difficulty_complex",
    "retry_count",
    "conflict_side_chars",
    "enclosing_node_lines",
    "self_reported_confidence",
    # Pre-resolution conflict severity: low=0/medium=1/high=2,
    # computed at extraction from hunk size + definition-touching + same-line
    # overlap. Recorded onto the feature spine by the orchestrator; the rules
    # risk engine already consumes it, so it belongs in the calibrated model's
    # vector too. Old stored models carry their own (shorter) feature_keys, so
    # adding this key here never breaks a loaded model.
    "conflict_severity",
    # TECP token-entropy: the model-side uncertainty signal,
    # reduced from the API's per-token logprobs at the adapter seam and carried
    # onto each candidate. Unlike the process-side signals above, this is a
    # direct read of how confident the LLM was token-by-token — the logit-free
    # input the conformal "flywheel" is designed around.
    "mean_token_entropy",
    # FactSelfCheck rationale-consistency: agreement over the
    # candidates' OWN intent claims (not their code text). Low intent_agreement
    # = candidates disagree about what they did = a hallucination/unstable-claim
    # signal orthogonal to text-consensus and validators. The count of
    # minority-asserted facts is a complementary "how much did candidates
    # disagree" signal. Both are computed post-hoc from rationales already
    # generated — zero extra LLM calls.
    "intent_agreement",
    "low_consistency_fact_count",
    # History-aware features (#history step 8): compact signals about the
    # conflict's replay position and future-commit relevance. Advisory — these
    # flow from the HistoryQueryService through _merge_resolution_features. Old
    # models carry their own (shorter) feature_keys, so adding these never
    # breaks a loaded model.
    "history_future_file_touch_count",
    "history_future_region_touch_count",
    "history_source_commit_index",
    "history_has_context",
    # Future-obligation evidence (#idea 7): how many obligations applied and how
    # many the candidate dropped. Lets calibration learn that obligation-dropping
    # candidates fail downstream. Added in-place; old models carry shorter keys.
    "future_obligation_count",
    "future_obligation_dropped_count",
)


def features_to_vector(
    features: dict[str, Any], keys: tuple[str, ...] = _FEATURE_KEYS
) -> list[float]:
    """Extract a fixed-order numeric feature vector from a features dict.

    Booleans become 0.0/1.0; ints/floats pass through; missing keys are 0.0.
    ``keys`` selects the feature order; a loaded model MUST pass its own
    serialized ``feature_keys`` so coefficients line up against the features
    the model was fit on. The default is the current ``_FEATURE_KEYS`` (used
    only when fitting a new model or when a caller has no serialized keys).
    """
    out: list[float] = []
    for key in keys:
        val = features.get(key, 0)
        if isinstance(val, bool):
            out.append(1.0 if val else 0.0)
        elif isinstance(val, (int, float)):
            # RR37-37 (RR34-20's wall, the runtime half): a NaN feature
            # rode into predict_proba (sigmoid(NaN)=NaN; the gate's
            # NaN >= threshold is False and accepts everything it
            # cannot rank) and collapsed the conformal p-value to the
            # formula floor
            import math as _math
            out.append(float(val) if _math.isfinite(val) else 0.0)
        else:
            out.append(0.0)
    return out


@dataclass
class CalibrationModel:
    """A fitted logistic-regression model (coefficients + intercept + threshold).

    ``predict_proba(features)`` returns the estimated probability of FAILURE
    (0=safe, 1=will fail). At runtime this is a dot-product + sigmoid — no
    numpy/sklearn dependency.
    """

    coefficients: list[float]
    intercept: float
    threshold: float  # escalate if proba >= threshold
    feature_keys: tuple[str, ...] = _FEATURE_KEYS

    def predict_proba(self, features: dict[str, Any]) -> float:
        # Vectorize against THIS model's serialized feature_keys (not the
        # global _FEATURE_KEYS) so coefficients line up against the features
        # the model was fit on. A length mismatch (corrupt/hand-edited model)
        # degrades to a neutral prediction rather than silently misaligning.
        if len(self.coefficients) != len(self.feature_keys):
            warnings.warn(
                f"CalibrationModel has {len(self.coefficients)} coefficients but "
                f"{len(self.feature_keys)} feature_keys; returning a neutral "
                f"prediction (the model is corrupt/unsupported).",
                stacklevel=2,
            )
            return 0.5
        vec = features_to_vector(features, self.feature_keys)
        z = self.intercept
        for w, x in zip(self.coefficients, vec):
            z += w * x
        return sigmoid(z)

    def to_dict(self) -> dict[str, Any]:
        return {
            "coefficients": self.coefficients,
            "intercept": self.intercept,
            "threshold": self.threshold,
            "feature_keys": list(self.feature_keys),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CalibrationModel":
        # RR25-06: the logistic model refuses payloads that are
        # not its own — a non-dict JSON crashes .get, and a
        # CONFORMAL dict whose alpha/threshold failed to parse
        # would otherwise load here as a logistic model whose
        # predict_proba answers the OPPOSITE question (P(fail)
        # vs the conformal p-value) — silent inversion, the
        # worst failure a calibrated gate can make.
        if not isinstance(d, dict):
            raise ValueError(
                "CalibrationModel payload must be a JSON object")
        if d.get("type") not in (None, "logistic"):
            raise ValueError(
                f"Unsupported CalibrationModel type: "
                f"{d.get('type')!r}")
        keys = tuple(d.get("feature_keys", _FEATURE_KEYS))
        # RR34-20: the RR26-19 non-finite law at the loaders — the
        # family's own _float_value RAISES on bools/NaN/inf, so a
        # corrupt model (json.loads accepts bare NaN/Infinity, and
        # float("nan") converts the string) dies in load's existing
        # except -> None -> the honest rules passthrough, instead of
        # a NaN threshold making the logistic gate accept everything
        # while appearing active.
        from capybase.calibration_profile import _float_value
        return cls(
            coefficients=[_float_value("model", f"c{i}", w)
                          for i, w in enumerate(
                              d.get("coefficients", []))],
            intercept=_float_value(
                "model", "intercept", d.get("intercept", 0.0)),
            threshold=_open_unit_float(
                "model", "threshold", d.get("threshold", 0.7)),
            feature_keys=keys,
        )

    @classmethod
    def load(cls, path: str | Path) -> "CalibrationModel | None":
        """Load a model from JSON, or return None if the file is
        absent or corrupt (a broken model degrades to the honest
        passthrough, never crashes engine construction)."""
        p = Path(path)
        if not p.is_file():
            return None
        try:
            return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, KeyError, ValueError,
                TypeError, AttributeError):
            return None


# ---------------------------------------------------------------------------
# Conformal risk model (split conformal prediction)
# ---------------------------------------------------------------------------


@dataclass
class ConformalRiskModel:
    """A split-conformal-calibrated escalation guardrail.

    Unlike ``CalibrationModel`` (fixed threshold), this derives the escalation
    threshold from a calibration set: ``predict_proba`` returns the conformal
    p-value — the fraction of calibration examples with a higher nonconformity
    score (the nonconformity score is 1−P(correct label); high = atypical). If
    p-value < α, the candidate is escalated. All inference is pure-Python
    (dot-product + lookup); sklearn is only needed offline for fitting. When the
    calibration scores are empty (no data yet), this falls back to the logistic
    model's threshold.

    Caveat — this is an EMPIRICAL calibrated guardrail, not a formal coverage
    guarantee. A true split-conformal coverage statement ("with probability
    ≥ 1−α an accepted merge is correct") requires exchangeability AND labels
    that are ground-truth correctness. The labels fit here are capybase's
    accepted/escalated *outcomes* — a proxy for correctness (an escalated merge
    may be correct; an accepted one may be subtly wrong). Treat α as a tuned
    escalation strictness knob, not a proven false-accept bound, until the
    labels are validated against human/blessed correctness.
    """

    coefficients: list[float]
    intercept: float
    alpha: float  # escalation strictness (lower = escalate more); NOT a proven coverage bound
    calibration_scores: list[float] = field(default_factory=list)
    feature_keys: tuple[str, ...] = _FEATURE_KEYS
    # TECP entropy threshold: the (1-alpha) quantile of mean
    # token-entropy over accepted calibration outcomes. When set, a candidate
    # whose ``mean_token_entropy`` feature exceeds it is escalated regardless
    # of the logistic p-value (high token-level uncertainty = nonconforming).
    # None (no data, or entropy capture never enabled) → this check is skipped.
    tecp_entropy_threshold: float | None = None

    def predict_proba(self, features: dict[str, Any]) -> float:
        """Return the conformal p-value under the success hypothesis.

        Convention (shared with ``scripts/fit_calibration.py::_fit_conformal``):
        the nonconformity score is ``1 - P(true label)`` — *high = atypical*.

        - For a calibration SUCCESS (label=0): ``s = 1 - P(success)`` (high when
          the model wrongly predicted failure).
        - For a calibration FAILURE (label=1): ``s = 1 - P(fail)`` (high when
          the model wrongly predicted success).
        - For a NEW candidate whose label is unknown but we are testing the
          success hypothesis: ``s = 1 - P(success) = P(fail)`` (high when the
          model thinks the candidate will fail = nonconforming with success).

        p-value = fraction of calibration scores strictly greater than the
        candidate's score, plus the ``(+1)/(n+1)`` smoothing term. A candidate
        that is LESS atypical than most calibration examples (low nonconformity)
        gets a HIGH p-value (looks like the successful majority → accept). A
        candidate that is MORE atypical than the bulk gets a LOW p-value
        (outlier → escalate via ``should_escalate`` when ``< alpha``).
        """
        # Vectorize against THIS model's feature_keys (see CalibrationModel).
        if len(self.coefficients) != len(self.feature_keys):
            warnings.warn(
                f"ConformalRiskModel has {len(self.coefficients)} coefficients but "
                f"{len(self.feature_keys)} feature_keys; returning a neutral "
                f"prediction (the model is corrupt/unsupported).",
                stacklevel=2,
            )
            return 0.5
        vec = features_to_vector(features, self.feature_keys)
        z = self.intercept
        for w, x in zip(self.coefficients, vec):
            z += w * x
        proba_fail = sigmoid(z)
        # Candidate nonconformity under the success hypothesis: high = the
        # model thinks it will fail = atypical/nonconforming.
        candidate_score = proba_fail  # = 1 - P(success)
        if not self.calibration_scores:
            # No calibration data: the RAW logistic success probability on
            # the p-value scale (RR19-49: the old fallback returned
            # proba_fail ITSELF — a HIGH value for the most atypical
            # candidate, but this function's contract (the docstring and
            # should_escalate's < alpha check) reads HIGH as 'conforms to
            # the successful majority → accept': an uncalibrated model
            # accepted its worst candidates and escalated its best —
            # the scale, not the calibration, was inverted).
            return 1.0 - proba_fail
        n = len(self.calibration_scores)
        # p-value = share of calibration points MORE atypical than this
        # candidate (strictly-greater nonconformity). Add the standard
        # (n+1) smoothing so p-values are never exactly 0 or 1.
        count_greater = sum(1 for s in self.calibration_scores if s > candidate_score)
        return (count_greater + 1) / (n + 1)

    @property
    def threshold(self) -> float:
        """The effective escalate threshold (= alpha)."""
        return self.alpha

    def should_escalate(self, features: dict[str, Any]) -> bool:
        """True if the candidate is nonconforming: either the conformal p-value
        falls below alpha (logistic outlier), or — when a TECP entropy threshold
        was fit — the candidate's ``mean_token_entropy`` exceeds it (token-level
        uncertainty outlier). Either signal alone is sufficient to escalate."""
        return self.escalation_signal(features) is not None

    def escalation_signal(self, features: dict[str, Any]):
        """RR34-22: WHICH signal fired (report-counts-what-happened —
        the seam's reason must name the deciding signal) —
        ("conformal", detail) / ("tecp", detail) / None."""
        if self.predict_proba(features) < self.alpha:
            return ("conformal",
                    f"conformal p-value {self.predict_proba(features):.2f}"
                    f" < alpha {self.alpha:.2f}")
        if self.tecp_entropy_threshold is not None:
            mte = features.get("mean_token_entropy")
            try:
                if mte is not None and float(mte) > self.tecp_entropy_threshold:
                    return ("tecp",
                            f"TECP entropy {float(mte):.3f} > threshold "
                            f"{self.tecp_entropy_threshold:.3f}")
            except (TypeError, ValueError):
                pass
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "conformal",
            "coefficients": self.coefficients,
            "intercept": self.intercept,
            "alpha": self.alpha,
            "calibration_scores": self.calibration_scores,
            "feature_keys": list(self.feature_keys),
            "tecp_entropy_threshold": self.tecp_entropy_threshold,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ConformalRiskModel":
        keys = tuple(d.get("feature_keys", _FEATURE_KEYS))
        threshold = d.get("tecp_entropy_threshold")
        # RR34-20: the non-finite law here too — a NaN alpha makes
        # both should_escalate arms always-False (the entire
        # conformal guardrail dead); NaN calibration scores bias the
        # p-values. Corrupt models die in load -> None.
        from capybase.calibration_profile import _float_value
        return cls(
            coefficients=[_float_value("conformal", f"c{i}", w)
                          for i, w in enumerate(
                              d.get("coefficients", []))],
            intercept=_float_value(
                "conformal", "intercept", d.get("intercept", 0.0)),
            alpha=_open_unit_float(
                "conformal", "alpha", d.get("alpha", 0.1)),
            calibration_scores=[
                _float_value("conformal", f"s{i}", s)
                for i, s in enumerate(
                    d.get("calibration_scores", []))],
            feature_keys=keys,
            tecp_entropy_threshold=(
                _float_value("conformal", "tecp_entropy_threshold",
                             threshold)
                if threshold is not None else None
            ),
        )

    @classmethod
    def load(cls, path: str | Path) -> "ConformalRiskModel | None":
        p = Path(path)
        if not p.is_file():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict) or d.get("type") != "conformal":
                return None
            return cls.from_dict(d)
        except (OSError, json.JSONDecodeError, KeyError, ValueError,
                TypeError, AttributeError):
            return None


# ---------------------------------------------------------------------------
# Dataset (for offline fitting)
# ---------------------------------------------------------------------------


@dataclass
class CalibrationDataset:
    """A (features, label) table built from the experience store.

    The label is 1.0 if the outcome was rejected/escalated (a failure), 0.0 if
    accepted. Used by the offline ``fit_calibration`` script; not needed at
    runtime.
    """

    rows: list[tuple[list[float], float]]

    @classmethod
    def from_store(cls, store: ExperienceStore) -> "CalibrationDataset":
        rows: list[tuple[list[float], float]] = []
        for exp in store:
            # RR34-25: the exact outcome vocabulary — every foreign
            # or typo'd value ("accepetd", "aborted", "safe_skipped")
            # silently counted as FAILURE under the bare else, biasing
            # the fitted threshold (the derive_priors discipline:
            # count only exact-normalized matches; unknowns are
            # skipped, never labeled).
            if exp.outcome == "accepted":
                label = 0.0
            elif exp.outcome in ("rejected", "escalated"):
                label = 1.0
            else:
                continue
            vec = features_to_vector(exp.validator_features)
            rows.append((vec, label))
        return cls(rows)

    @property
    def n(self) -> int:
        return len(self.rows)

    @property
    def n_positive(self) -> int:
        return sum(1 for _, y in self.rows if y >= 0.5)


# ---------------------------------------------------------------------------
# CalibratedRiskEngine
# ---------------------------------------------------------------------------


class CalibratedRiskEngine:
    """A risk engine that overrides accept/escalate with a learned threshold.

    Produces the same ``RiskDecision`` shape as ``RiskEngine`` (the orchestrator
    consumes only ``action``). Technical failures (request/parse/truncated/lsp)
    and genuine refusals are still routed by the rules engine — calibration
    only affects the accept path: a candidate that PASSES all hard checks but
    has a high predicted failure probability is escalated to human review
    instead of accepted automatically.

    When no fitted model is loaded, this delegates entirely to ``RiskEngine``
    (transparent passthrough).
    """

    def __init__(
        self,
        *,
        max_retries_per_unit: int = 2,
        model: CalibrationModel | None = None,
        fallback: RiskEngine | None = None,
        entropy_escalate_threshold: float = 0.6,
        min_agreement: float = 0.0,
        max_critic_retries_per_unit: int = 0,
        critic_confidence_escalate_threshold: float = 0.8,
        max_recovery_retries_per_unit: int = 1,
        enable_recovery_retry: bool = True,
    ) -> None:
        self.fallback = fallback or RiskEngine(
            max_retries_per_unit=max_retries_per_unit,
            entropy_escalate_threshold=entropy_escalate_threshold,
            min_agreement=min_agreement,
            max_critic_retries_per_unit=max_critic_retries_per_unit,
            critic_confidence_escalate_threshold=critic_confidence_escalate_threshold,
            max_recovery_retries_per_unit=max_recovery_retries_per_unit,
            enable_recovery_retry=enable_recovery_retry,
        )
        self.model = model

    @classmethod
    def from_config(
        cls,
        *,
        max_retries_per_unit: int,
        model_path: str,
        escalate_threshold: float,
        entropy_escalate_threshold: float = 0.6,
        min_agreement: float = 0.0,
        max_critic_retries_per_unit: int = 0,
        critic_confidence_escalate_threshold: float = 0.8,
        max_recovery_retries_per_unit: int = 1,
        enable_recovery_retry: bool = True,
    ) -> "CalibratedRiskEngine":
        """Build from config: load the conformal model if present, else the
        logistic calibration model, else passthrough."""
        model = ConformalRiskModel.load(model_path)
        if model is None:
            model = CalibrationModel.load(model_path)
            if model is not None:
                # RR38-74's OTHER intake (the re-review's find): the
                # loaded threshold is walled at from_dict, but this
                # config overwrite rode a plain unconstrained float —
                # a hand-edited escalate_threshold of 0/1/5 degenerated
                # the live logistic gate exactly as the finding named
                # (the wall real at load, dead at the gate). Fail fast
                # at startup: a config error is loud, never a silent
                # inert/always-escalating guardrail.
                model.threshold = _open_unit_float(
                    "calibration", "escalate_threshold",
                    escalate_threshold)
        return cls(
            max_retries_per_unit=max_retries_per_unit,
            model=model,
            entropy_escalate_threshold=entropy_escalate_threshold,
            min_agreement=min_agreement,
            max_critic_retries_per_unit=max_critic_retries_per_unit,
            critic_confidence_escalate_threshold=critic_confidence_escalate_threshold,
            max_recovery_retries_per_unit=max_recovery_retries_per_unit,
            enable_recovery_retry=enable_recovery_retry,
        )

    def decide(
        self,
        result: VerificationResult,
        *,
        retry_count: int,
        failure_kind: str = "",
        consensus_entropy: float | None = None,
        consensus_agreement: float | None = None,
        critic_retry_count: int = 0,
        recovery_retry_count: int = 0,
        suspected_validator_error: bool = False,
        samples_ceiling_retries: int | None = None,
    ) -> RiskDecision:
        decision = self.fallback.decide(
            result,
            retry_count=retry_count,
            failure_kind=failure_kind,
            consensus_entropy=consensus_entropy,
            consensus_agreement=consensus_agreement,
            critic_retry_count=critic_retry_count,
            recovery_retry_count=recovery_retry_count,
            suspected_validator_error=suspected_validator_error,
            samples_ceiling_retries=samples_ceiling_retries,
        )
        # Calibration only overrides the ACCEPT path: a candidate that passed
        # all hard checks but is predicted likely to fail gets escalated.
        if decision.action == "accept" and self.model is not None:
            proba = self.model.predict_proba(result.features)
            # Conformal model: escalate via its canonical nonconformity check
            # (p-value < alpha, OR — when a TECP entropy threshold was fit — the
            # candidate's mean_token_entropy exceeds it). predict_proba returns a
            # p-value here (HIGH = safe), so the logistic ``proba >= threshold``
            # comparison below does NOT apply to it.
            if isinstance(self.model, ConformalRiskModel):
                # RR34-22: the reason names the signal that FIRED
                # (the old string asserted "p-value < alpha"
                # unconditionally — false on a TECP-only escalation)
                # and risk_score carries the candidate NONCONFORMITY
                # (1 - p-value), not the p-value — risk.py's
                # convention is HIGH = risky; a conformal p-value is
                # HIGH = safe (opposite polarity per model type).
                _sig = self.model.escalation_signal(result.features)
                if _sig is not None:
                    return RiskDecision(
                        action="escalate",
                        reasons=decision.reasons + [_sig[1]],
                        risk_score=1.0 - proba,
                        required_followups=[
                            "calibrated escalation: nonconforming with accepted outcomes"
                        ],
                    )
                return RiskDecision(
                    action=decision.action,
                    reasons=decision.reasons,
                    risk_score=1.0 - proba,
                    required_followups=decision.required_followups,
                )
            # Logistic model: escalate when predicted failure proba crosses the
            # tuned threshold.
            if proba >= self.model.threshold:
                return RiskDecision(
                    action="escalate",
                    reasons=decision.reasons + [
                        f"calibrated risk {proba:.2f} >= threshold {self.model.threshold:.2f}"
                    ],
                    risk_score=proba,
                    required_followups=["calibrated escalation: high predicted failure risk"],
                )
            # Attach the calibrated score to the accepted decision.
            return RiskDecision(
                action=decision.action,
                reasons=decision.reasons,
                risk_score=proba,
                required_followups=decision.required_followups,
            )
        return decision
