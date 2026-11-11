"""RF-917 (RR45-04): the shared terminal_reason infra predicate.

ONE law for every harvest consumer — the harness's own closed infra
vocabulary (live_eval_realworld's ``_excluded`` at the summary law,
harvest_census, make_results_round, derive_priors). Before this module
the predicate landed at two consumers (harvest_analysis,
harvest_census) while three siblings kept excluding SAFE_SKIP alone
(merge_harvest_tables, r2_landing) or routing on prose keywords
(triage_harvest) — infra rows deflated the real-conflict rates and
filled the defect work list (probed: SETUP_FAILED + INFRA_LOST rows in
a four-row table read 1/3 = 33.3% where the law scores 1/1 = 100%).
"""

from __future__ import annotations

#: The terminal reasons that are NEVER resolver outcomes.
INFRA_TERMINAL_REASONS = ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST")


def is_infra_row(row: dict) -> bool:
    """True when the row's terminal_reason is in the infra vocabulary
    (a missing/empty terminal_reason is a REAL row — a resolver
    outcome, never excluded on absence)."""
    return (row.get("terminal_reason") or "") in INFRA_TERMINAL_REASONS
