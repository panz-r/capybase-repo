"""Every float knob of every config class refuses ``nan`` and ``inf``.

pydantic admits both into a bare ``float`` field and TOML 1.0 has both
literals, and each of these knobs feeds a comparison: ``x > nan`` is never
true, a deadline of ``now + nan`` never expires — a vacuous gate in one
direction while the run looks configured. One wall for the family: a knob
without a range row is still walled finite, and a float field added
without either fails this test until it carries a wall.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from capybase import config as config_mod


def _float_field_seats() -> list[tuple[type, str]]:
    """(config class, field) for every float-typed field of every config
    class declared in capybase.config."""
    seats: list[tuple[type, str]] = []
    for obj in vars(config_mod).values():
        if (isinstance(obj, type) and issubclass(obj, BaseModel)
                and obj.__module__ == config_mod.__name__):
            for name, field in obj.model_fields.items():
                ann = field.annotation
                if ann is float or float in getattr(ann, "__args__", ()):
                    seats.append((obj, name))
    return seats


_PARAMS = _float_field_seats()
assert _PARAMS, "the float-field census found no seats"

_IDS = [f"{cls.__name__}.{name}" for cls, name in _PARAMS]


@pytest.mark.parametrize("cls,name", _PARAMS, ids=_IDS)
@pytest.mark.parametrize("bad", [float("nan"), float("inf")],
                         ids=["nan", "inf"])
def test_float_knob_refuses_nonfinite(cls, name, bad):
    with pytest.raises(ValidationError) as excinfo:
        cls(**{name: bad})
    assert name in str(excinfo.value), (
        f"{cls.__name__}.{name} refused {bad!r} without naming the field: "
        f"{excinfo.value}")
