"""REVIEW-REPORT-31's adjacent observation (the ledger's own): the
census's real-conflict denominator excluded SAFE_SKIP alone — infra
rows (SETUP_FAILED, INFRA_LOST: never resolver outcomes) rode the
headline PASS rate, the clickhouse-0003 doctrine the harness summary
enforces but this consumer forgot."""

from __future__ import annotations

from pathlib import Path

import importlib.util
import sys

REPO = Path(__file__).resolve().parent.parent


def _load_census():
    spec = importlib.util.spec_from_file_location(
        "hc_rr43", REPO / "scripts" / "harvest_census.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["hc_rr43"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("hc_rr43", None)
    return m


def _row(verdict, tr=""):
    return {"verdict": verdict, "terminal_reason": tr,
            "dataset": "d"}


def test_the_real_conflict_denominator_excludes_infra():
    """One PASS + one SETUP_FAILED + one INFRA_LOST + one SAFE_SKIP:
    the denominator is the PASS alone (rate 1.0) — the old filter
    (SAFE_SKIP-only) read 1/3, absorbing the machine's own failures
    as resolver outcomes."""
    m = _load_census()
    rows = [
        _row("PASS"),
        _row("SETUP_FAILED", tr="SETUP_FAILED"),
        _row("ESCALATE", tr="INFRA_LOST"),
        _row("SAFE_SKIP", tr="SAFE_SKIP"),
    ]
    v = m._verdict_census(rows)
    assert v["real_conflicts"] == 1
    assert v["real_pass"] == 1
    assert v["real_pass_rate"] == 1.0
    # the verdict DISTRIBUTION stays the full partition (it is not a
    # denominator)
    assert v["verdicts"] == {"PASS": 1, "SETUP_FAILED": 1,
                             "ESCALATE": 1, "SAFE_SKIP": 1}
    # an ESCALATE with a resolver-class terminal_reason (or none)
    # STAYS in the denominator — only the infra vocabulary leaves
    rows2 = [_row("PASS"), _row("ESCALATE", tr="REPAIR_FAILURE")]
    v2 = m._verdict_census(rows2)
    assert v2["real_conflicts"] == 2
