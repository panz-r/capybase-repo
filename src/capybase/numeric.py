"""RF-711/RF-717/RF-722 (REPORT-23 §4): the numeric intake readers,
ONE spelling each.

The finite-float law's integer and float siblings: every threshold,
window, rate, wall, bar, and sort key crosses one reader, and a
non-finite or mistyped value becomes the documented default (or a
``None`` the caller must name) — never a bare ``float()``/``int()``
that admits ``Infinity`` (the OverflowError that aborts calibration),
``true`` (the 1-token window), or ``NaN`` (the vacuous gate:
``x < nan`` is False, so a two-bars gate passes on nothing).
"""

from __future__ import annotations

import math


def positive_int(value) -> "int | None":
    """RF-711 (RR35-03): a positive integer, or None. Rejects bool
    BY NAME (``True`` is an int to isinstance — a JSON ``true``
    became a 1-token context window), rejects non-finite floats
    (``int(inf)`` raises OverflowError OUTSIDE the probe's try — the
    "never raises / calibrate always produces a profile" law), and
    rejects everything non-positive."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    # RR40-40 (RF-837): a FRACTIONAL float truncated to a NON-POSITIVE
    # int (0.5 -> 0) crossed a wall that documents positive-integer
    # semantics; an integral float (2048.0) still loads — the value
    # must be exactly representable
    if int(value) != value:
        return None
    if value <= 0:
        return None
    return int(value)


def finite_float(value, default=None):
    """RF-717/RF-722 (RR35-19/RR35-25/RR35-39): a finite float, or
    the documented ``default``. Bools are refused by name; numeric
    strings coerce (a hand-edited profile's ``"0.35"`` loads, its
    ``"nan"`` walls to the default); NaN/±inf wall to the default —
    never a vacuous gate, never a bare token persisted onward."""
    if isinstance(value, bool):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default
