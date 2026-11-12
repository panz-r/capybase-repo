"""Calibrated confidence — historical pass rates per conflict class.

The candidate-ref design's last acceptance piece: "Confidence should be
calibrated from observed historical outcomes for the relevant conflict
class. It should not come from the proposing model saying that it is
confident."

This module derives the calibration table from EXISTING measurement
(the eval results files — the merged latest-wins dataset sprint-27
assembled is exactly this) and exposes the per-class prior. The prior
INFORMS the review decision (a tier-B candidate in a class with a 95%
historical pass reads differently from one in a 40% class); it never
flips a tier on its own — evidence decides, priors annotate. That
boundary is deliberate: promoting on a prior would be gaming the
acceptance policy, the exact failure the design's "resolver never
decides safety" rule exists to prevent.

Class granularity: the honest key available in results data is
``language`` ( finer classes — conflict type, size bucket — need unit
metadata the results don't carry; when they do, widen ``_class_key``).
"""

from __future__ import annotations

import json
import math
from pathlib import Path


def _class_key(record: dict) -> str | None:
    """The conflict-class key for one result record (language today).

    RR26-01: NORMALIZED at ingestion — results data carries mixed
    casings ("Python"/"python"/" Rust "), and the raw keys split one
    language's samples across bins; prior_for's symmetric lookup
    fold then clobbered one variant with the other, so a class with
    22 recorded outcomes read n=10 and fell below the minimum
    sample — valid priors silently discarded."""
    lang = record.get("language") or "?"
    key = str(lang).strip().lower()
    return key if key else "?"


def derive_priors(records: list[dict]) -> dict[str, dict]:
    """Historical pass rates per class from result records.

    SAFE_SKIP / SETUP_FAILED records are excluded (they carry no
    resolution outcome), and INFRA_LOST too (RR43-22/RF-896: the
    verdict was lost to infrastructure — S28-159's recovery class and
    IC19's dead-child row — never a resolver outcome; a PASS + one
    dead-child row read pass_rate 0.5, poisoning the prior with the
    machine's own failure). Returns ``{class: {"n": int, "pass_rate":
    float}}`` — pass_rate counts PASS only (WORKING is a graded
    success, not a PASS; conflating them would inflate confidence).
    """
    agg: dict[str, dict[str, int]] = {}
    for r in records:
        # RR46-15 (RF-925): both infra shapes skip — the canonical
        # terminal_reason mint AND the verdict-only shapes (the scenario
        # twins mint verdict-only SAFE_SKIP; _recover_infra_lost's
        # verdict-as-reason is belt-and-braces with its terminal_reason)
        if r.get("terminal_reason") in (
                "SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST") or \
                r.get("verdict") in ("SAFE_SKIP", "INFRA_LOST"):
            continue
        verdict = r.get("verdict")
        if not verdict:
            continue  # RR46-15: verdict-less = unmeasured, never a failure
        key = _class_key(r)
        if key is None:
            continue
        cell = agg.setdefault(key, {"n": 0, "pass": 0})
        cell["n"] += 1
        # RR26-01: the verdict folds case- and space-insensitively —
        # a lowercased "pass" record counted as a failure and
        # depressed the class's pass_rate to 0.0
        if str(verdict).strip().upper() == "PASS":
            cell["pass"] += 1
    return {
        k: {"n": v["n"], "pass_rate": round(v["pass"] / v["n"], 4)}
        for k, v in agg.items() if v["n"] > 0
    }


def save_priors(priors: dict, path: str | Path) -> None:
    """RR34-27: ATOMIC (tmp + PID + os.replace) — the family's
    ModelProfile.save law, carried to its one remaining writer; a
    torn write left truncated JSON, the only reader returns None,
    and the priors are silently disabled for every later run. Now the
    ONE shared spelling (RF-721): finally-cleanup plus
    ``allow_nan=False`` at the seat — priors are floats, and a NaN
    prior persisted as a bare token is a save-time error, never a
    vacuous retrieval floor."""
    from capybase.atomic_io import atomic_write_json
    atomic_write_json(path, priors, indent=2)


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
