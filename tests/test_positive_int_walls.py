"""The consideration gates' corpus bars cross the named intake reader.

The consideration gates walled their corpus bars with a hand-rolled
isinstance test instead of ``numeric.positive_int`` — the module whose
docstring says the numeric intake readers are ONE spelling each. The
hand-rolled form refuses an integral float (``40.0``) that the named
reader accepts, so a caller threading a JSON-decoded bar lost its
value to the silent default. This pin holds the reader's own semantics
at the enforcement gate: an integral float survives, garbage (bools,
strings, zero, negatives, fractional and non-finite floats) still
walls to the documented default.
"""

from __future__ import annotations

from capybase.semantic_enforcement import (
    MIN_SHADOWED,
    consider_enforcement,
)

#: an integral float: positive_int accepts it, the hand-rolled wall did not
_INTEGRAL_FLOAT = 40.0

#: garbage of each shape the reader refuses
_GARBAGE = (True, "40", 0, -3, 2.5, float("nan"))


def test_enforcement_min_shadowed_takes_the_named_readers_semantics():
    d = consider_enforcement([], min_shadowed=_INTEGRAL_FLOAT)
    assert d.min_shadowed == 40
    for bad in _GARBAGE:
        d = consider_enforcement([], min_shadowed=bad)
        assert d.min_shadowed == MIN_SHADOWED
