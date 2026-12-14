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


# ---------------------------------------------------------------- 08

def test_r67_08_profile_fusion_method_outside_the_two_choices_refused():
    """memory.fusion_method was walled at the TOML door only: the config
    validator refuses an unknown choice when the TOML loads, but the
    calibration profile is the knob's other writer — from_dict took any
    string, and the provider path assigns it onto the live config where
    pydantic runs no validator on assignment. So the same typo the
    config door refuses ("dbfs") loaded clean from a profile and every
    hybrid retrieval ranked by rrf, silently, while the applied report
    named the retrieval section. RetrievalProfile.problems() now
    refuses anything outside the two choices, with the tuple spelled
    once in the config module and read by both doors. The empty string
    is the absent marker ("no method stated") and is not refused."""
    import pytest

    from capybase.calibration_profile import ModelProfile

    base = {"model": "m1", "prompt": {},
            "capability": {"max_tokens": 4096,
                           "generation_timeout_seconds": 60}}
    # the profile door takes the typo clean (red on the tree)
    with pytest.warns(UserWarning, match="fusion_method"):
        assert ModelProfile.from_dict(
            {**base, "retrieval": {"fusion_method": "dbfs"}}) is None
    # one tuple, two readers
    from capybase.config import FUSION_METHODS
    assert FUSION_METHODS == ("rrf", "dbsf")
    from capybase.calibration_profile import RetrievalProfile
    assert RetrievalProfile(fusion_method="dbfs").problems()
    assert RetrievalProfile(fusion_method="isr").problems()
    assert RetrievalProfile(fusion_method="").problems() == []
    assert RetrievalProfile(fusion_method="rrf").problems() == []
    assert RetrievalProfile(fusion_method="dbsf").problems() == []


# ---------------------------------------------------------------- 105

def test_r67_105_mechanisms_skipped_note_names_the_base_config():
    """The mechanisms-skipped note extracted the detail's last
    parenthetical — which, since the keep paths began recording the
    base configuration, reads "samples=3, mechanisms two_pass" — and
    still suffixed "defaults recorded": the note a calibration
    persisted read, verbatim, "mechanisms skipped (samples=3,
    mechanisms two_pass); defaults recorded" — self-contradictory and
    false about what the profile carries. The note names what was
    recorded now. The elided sweep (the --dry-run path) feeds the same
    template the early-exit path feeds."""
    from tests.test_probes import CalibClient
    from capybase.config import ModelConfig
    from capybase.probes import run_calibration

    cfg = ModelConfig(model="vibethink", samples=3, two_pass=True)
    report = run_calibration(
        CalibClient(), cfg,
        run_mechanisms=False, run_prompt_profile=False)
    note = next(n for n in report.profile.notes
                if n.startswith("mechanisms skipped"))
    assert "defaults recorded" not in note, note
    assert "base config recorded" in note, note
    assert "samples=3" in note, note
