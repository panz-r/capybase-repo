"""Calibrated confidence — historical pass rates per conflict class.

The candidate-ref design's last acceptance piece: "Confidence should be
calibrated from observed historical outcomes for the relevant conflict
class. It should not come from the proposing model saying that it is
confident."

This module loads a calibration table of observed historical outcomes
per conflict class and exposes the per-class prior. The prior
INFORMS the review decision (a tier-B candidate in a class with a 95%
historical pass reads differently from one in a 40% class); it never
flips a tier on its own — evidence decides, priors annotate. That
boundary is deliberate: promoting on a prior would be gaming the
acceptance policy, the exact failure the design's "resolver never
decides safety" rule exists to prevent.

Class granularity: the honest key available in results data is
``language``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path


def load_priors(path: str | Path) -> dict | None:
    """Load a priors table; None (priors disabled) when absent/unreadable."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        # RR19-34: the read half of save_priors' utf-8 pair (a hand-edited
        # or future non-ASCII table must not ride the locale's default
        # encoding — a LANG=C container would disable priors invisibly).
        data = json.loads(p.read_text(encoding="utf-8"))
        # RR26-01: a non-dict root (a placeholder [], a scalar) or a
        # non-dict entry is a malformed table — priors disable,
        # never crash the acceptance loop at prior_for's .items()
        if not isinstance(data, dict):
            return None
        # RR37-46: validate what the READERS read — a string "n" or a
        # JSON-null pass_rate loaded and detonated in prior_for/
        # prior_reason (TypeError), and the caller's advisory blanket
        # turned "disable priors" into "disable the whole accept
        # report"
        clean = {}
        for k, v in data.items():
            if not isinstance(v, dict):
                return None
            n, pr = v.get("n"), v.get("pass_rate", 0.0)
            if isinstance(n, bool) or not isinstance(n, int) \
                    or isinstance(pr, bool) \
                    or not isinstance(pr, (int, float)) \
                    or (isinstance(pr, float)
                        and not math.isfinite(pr)):
                # RR38-55 (the residual leg): a NaN pass_rate passes
                # the isinstance gate and rendered 'nan% historical
                # pass' into the acceptance reason — non-finite is
                # malformed here exactly as at every numeric intake.
                continue          # this entry is malformed: skip it
            clean[k] = v       # byte-faithful (the save round-trip)
        return clean or None
    except Exception:  # noqa: BLE001 — a malformed table disables priors
        return None


def prior_for(priors: dict | None, language: str | None) -> dict | None:
    """The prior for one conflict class, when the sample is meaningful.

    Returns None below a minimum sample (default 20) — a 2-case 100%
    is not calibration, it's an anecdote.
    """
    if not isinstance(priors, dict) or not priors:
        return None
    # RR19-34 (calibrated): the pipeline's keys and lookups both read
    # unit.language VERBATIM (same source, same case), so this serves
    # hand-edited tables — and the normalization is SYMMETRIC (both the
    # table's keys and the lookup); the blueprint's lookup-only
    # lowercasing would have broken the verbatim pipeline (a "Python"
    # record's key missed by a "python" lookup of the same string).
    table = {str(k).strip().lower(): v for k, v in priors.items()}
    entry = table.get(str(language or "?").strip().lower())
    if not entry or entry.get("n", 0) < 20:
        return None
    return {"n": entry["n"], "pass_rate": entry.get("pass_rate", 0.0)}


def prior_reason(prior: dict | None) -> str:
    """The human-readable annotation the acceptance reasons carry."""
    if prior is None:
        return ""
    return (f"class calibration: {prior['pass_rate']*100:.0f}% "
            f"historical pass (n={prior['n']})")
