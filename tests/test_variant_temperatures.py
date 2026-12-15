"""The temperature portfolio holds one temperature per sample it is asked for.

The variant sampler draws one sample per prompt variant and indexes the
portfolio by the variant's number. The portfolio is built for exactly that
many variants, so the index always lands; this pin makes that contract a
fact a change cannot break silently (it used to be guarded by an arm that
could never fire).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.resolution_engine import ResolutionEngine


def _engine(diverse: bool) -> ResolutionEngine:
    return SimpleNamespace(config=SimpleNamespace(
        diverse_sampling=diverse, temperature=0.2, sampling_temperature=0.9))


def test_the_portfolio_holds_one_temperature_per_sample():
    for diverse in (False, True):
        engine = _engine(diverse)
        for asked in range(1, 8):
            temps = ResolutionEngine._sample_temperatures(engine, asked)
            assert len(temps) == asked, (diverse, asked, temps)
            # an override raises the exploratory arm and never sits below
            # itself; the conservative arm keeps the base temperature
            override = ResolutionEngine._sample_temperatures(
                engine, asked, 1.2)
            assert len(override) == asked, (diverse, asked, override)
            assert all(t == 0.2 or t >= 1.2 for t in override), override


def test_the_diverse_portfolio_has_both_arms():
    temps = ResolutionEngine._sample_temperatures(_engine(True), 4)
    assert set(temps) == {0.2, 0.9} and temps.count(0.9) == 2
    uniform = ResolutionEngine._sample_temperatures(_engine(False), 4)
    assert uniform == [0.2] * 4
