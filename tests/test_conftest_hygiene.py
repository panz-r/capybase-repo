"""Committed evidence pins for conftest-level hygiene machinery
(RF-950: a commit citing a pin must cite a COMMITTED, greppable test)."""

from __future__ import annotations


def test_rr53_05_profile_autouse_proof():
    """RR53-05: the RR52 close commit's evidence list named a "profile
    autouse proof" that was never committed (an ad-hoc manual probe).
    This IS the committed pin: mint a sentinel profile into the
    process global, drive the autouse's own teardown helper (the same
    code the conftest fixture runs after EVERY test), and assert the
    global is clean — the structural cure for the RR52-04/10
    profile-leak family, provable without depending on test ordering."""
    from capybase import prompt_profile as pp
    from tests.conftest import _force_reset_active_prompt_profile
    pp.set_active_profile(object())  # any non-None sentinel
    assert pp._ACTIVE_PROFILE is not None
    _force_reset_active_prompt_profile()
    assert pp._ACTIVE_PROFILE is None
