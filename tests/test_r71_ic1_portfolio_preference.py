"""R71-IC1 — the portfolio's union preference (CAPYBASE_TAKEOVER_
UNION_BAR's second landing, the prusaslicer-0012 lesson).

The cross-unit side portfolio took the FIRST passing side —
current-first by construction — and a deletion-heavy side compiles
VACUOUSLY (the live case's pre-continue build was literally `true`),
so the churn-majority replayed side (share ~0.96) never got a chance
while the collapse adjudication and the add_add consult both pointed
at it. Flag OFF: the standing first-passer law. Flag ON: the first
passer with share >= 0.5, else the highest-share passer — among
takes that all compile, content preservation wins; and the landed
union-poor take still flags the step (R68-IC2's law at this landing
too).
"""
from capybase.orchestrator import _pick_portfolio_side


def test_r71_ic1_flag_off_keeps_first_passer():
    """The standing law: flag OFF takes the first passer in
    evaluation order, whatever its share."""
    passers = [("current", 0.04), ("replayed", 0.96)]
    assert _pick_portfolio_side(passers, False) is passers[0]


def test_r71_ic1_healthy_first_passer_wins():
    """Flag ON: a first passer at/above the bar wins immediately —
    no preference churn on healthy takes."""
    passers = [("current", 0.75), ("replayed", 0.90)]
    assert _pick_portfolio_side(passers, True) is passers[0]


def test_r71_ic1_vacuous_first_passer_loses_to_content():
    """The live shape: current passes VACUOUSLY (share 0.04 — the
    1230-byte skeleton under a `true` build gate) while replayed
    carries the conflict union; flag ON prefers the content."""
    passers = [("current", 0.04), ("replayed", 0.96)]
    pick = _pick_portfolio_side(passers, True)
    assert pick[0] == "replayed" and pick[1] == 0.96


def test_r71_ic1_all_poor_passers_take_the_best():
    """When every passer is union-poor, the least-poor lands — and the
    landing still flags (R68-IC2's helper fires below 0.5)."""
    passers = [("current", 0.10), ("replayed", 0.30)]
    pick = _pick_portfolio_side(passers, True)
    assert pick[0] == "replayed" and pick[1] == 0.30


def test_r71_ic1_no_passers_declines():
    assert _pick_portfolio_side([], True) is None
    assert _pick_portfolio_side([], False) is None
