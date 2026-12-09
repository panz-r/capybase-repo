"""The risk score's severity bump must read the severity the feature map
actually carries.

The verification spine seeds the unit's severity STRING ("low" /
"medium" / "high", conflict_features' "severity" key) into
VerificationResult.features before decide() runs; the numeric
"conflict_severity" axis is minted later, at outcome recording. Reading
the numeric key at decide() time always took the default, so every
accepted merge got the same +0.1 and the documented "up to +0.2 for
high" never fired.
"""

import pytest

from capybase.conflict_model import VerificationResult
from capybase.risk import RiskEngine


def _decision(features: dict):
    result = VerificationResult(
        candidate_id="c", unit_id="u", passed=True, features=features)
    return RiskEngine().decide(result, retry_count=0)


def test_high_severity_earns_the_documented_bump():
    # No other risk signal: the whole score is the severity bump.
    assert _decision({"severity": "high"}).risk_score == pytest.approx(0.2)


def test_low_severity_adds_nothing():
    assert _decision({"severity": "low"}).risk_score == pytest.approx(0.0)


def test_absent_severity_defaults_to_medium():
    assert _decision({}).risk_score == pytest.approx(0.1)
