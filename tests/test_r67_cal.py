"""Round-67 calibration/probe pins (batch r67-cal): pins for seats in
probes.py, calibration_profile.py, provider_config.py and cli.py, each
built from synthetic profiles of the reviewed shape."""

from __future__ import annotations

import warnings


# ---------------------------------------------------------------- 07

def test_r67_07_non_object_safety_section_fails_the_load():
    """A profile whose 'safety' key holds a non-object (a number, a
    list, a string) loaded as if the section were absent: the fresh
    SafetyProfile() was installed, problems() stayed empty, no warning
    fired — while the prompt section raises on the same shape, and the
    comment over the safety intake states that a PRESENT value which
    fails its wall fails the load. A non-object reaches no wall, so
    the promise had a hole. The load fails now, naming the section and
    the shape it got; absence stays graceful."""
    import pytest

    from capybase.calibration_profile import ModelProfile

    base = {"model": "m1", "prompt": {},
            "capability": {"max_tokens": 4096,
                           "generation_timeout_seconds": 60}}
    for shape in (3, [2, 0, 2, 0.8], "strict"):
        with pytest.raises(ValueError, match="safety"):
            ModelProfile.from_dict({**base, "safety": shape})
    # absence stays graceful: the default quadruple, no warning
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        mp = ModelProfile.from_dict(dict(base))
    assert mp.safety.is_default
