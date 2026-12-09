"""Float walls on config gates that admit a bare float.

A NaN threshold is the vacuous gate: ``score < nan`` is False, so a floor
of ``nan`` admits every candidate while appearing configured; ``inf``
drops every one and silently voids the seat. TOML 1.0 carries ``nan`` and
``inf`` literals and pydantic admits both into a plain ``float`` field, so
each gate of this shape needs a finite-[0, 1] wall at load. The embedding
floor's wall is the pattern; these tests pin the repair-retrieval floor
to the same wall, through both intakes (direct construction and a TOML
file).
"""

from __future__ import annotations

import math
import textwrap

import pytest

from capybase.config import Config


def test_repair_retrieval_floor_direct_nan_is_refused():
    """``memory.repair_retrieval_min_similarity = nan`` refuses at
    construction (a NaN floor never drops a candidate)."""
    with pytest.raises(ValueError):
        Config.model_validate(
            {"memory": {"repair_retrieval_min_similarity": float("nan")}})


def test_repair_retrieval_floor_inf_and_out_of_unit_are_refused():
    """``inf`` voids the seat (drops every example); a value outside
    [0, 1] is not a similarity. Both refuse."""
    for bad in (float("inf"), float("-inf"), -0.1, 1.01):
        with pytest.raises(ValueError):
            Config.model_validate(
                {"memory": {"repair_retrieval_min_similarity": bad}})


def test_repair_retrieval_floor_toml_nan_is_refused_at_load(tmp_path):
    """The TOML intake refuses ``nan`` too — pydantic admits the
    literal, so the wall must fire through ``Config.load`` as well."""
    (tmp_path / "capybase.toml").write_text(textwrap.dedent(
        """\
        [memory]
        repair_retrieval_min_similarity = nan
        """))
    with pytest.raises(ValueError):
        Config.load(path=str(tmp_path / "capybase.toml"),
                    config_dir=tmp_path / "no-such-dir")


def test_repair_retrieval_floor_accepts_the_default_and_a_fine_value():
    """The default and a legal in-unit value still load."""
    cfg = Config.model_validate(
        {"memory": {"repair_retrieval_min_similarity": 0.7}})
    assert cfg.memory.repair_retrieval_min_similarity == pytest.approx(0.7)
    assert math.isfinite(Config().memory.repair_retrieval_min_similarity)
