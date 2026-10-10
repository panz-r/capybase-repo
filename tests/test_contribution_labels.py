"""M10-10: the contribution labels — unique only when the
mechanism IS the unit's final acceptance; no_effect for
unused work; unknown where the counterfactual is unknowable;
marginal/redundant RESERVED (would-have evidence is M10-13's).
"""

from capybase.contribution_labels import (
    MARGINAL, REDUNDANT, UNIQUE, UNKNOWN, NO_EFFECT,
    label_attempts,
)


def _a(mech, outcome, unit="u1"):
    return {"mechanism": mech, "outcome": outcome,
            "unit_id": unit, "path": "f.py"}


def test_only_a_mattered_is_unique():
    rows = label_attempts(
        [_a("exact_reuse", "declined"),
         _a("structural_resolve", "declined"),
         _a("list_union", "solved")],
        [{"unit_id": "u1", "via": "list_union"}],
        "completed")
    assert [r["contribution"] for r in rows] == \
        [NO_EFFECT, NO_EFFECT, UNIQUE]


def test_superseded_solve_is_no_effect():
    """A produced a candidate; B's later acceptance
    superseded it — A's solve was never USED."""
    rows = label_attempts(
        [_a("list_union", "solved"),
         _a("llm", "solved")],
        [{"unit_id": "u1", "via": "list_union"},
         {"unit_id": "u1", "via": "llm"}],   # the LAST wins
        "completed")
    assert rows[0]["contribution"] == NO_EFFECT
    assert rows[1]["contribution"] == UNIQUE


def test_escalated_is_unknown_never_laundered():
    rows = label_attempts(
        [_a("list_union", "solved"),
         _a("llm", "declined")],
        [{"unit_id": "u1", "via": "list_union"}],
        "escalated")
    assert all(r["contribution"] == UNKNOWN for r in rows)


def test_marginal_and_redundant_reserved():
    """The would-have evidence does not exist yet — asserting
    marginal/redundant from schedule alone would be the guess
    the registration forbids; the labels are reserved."""
    rows = label_attempts(
        [_a("sbcr", "declined"),      # seeded the solver?
         _a("llm", "solved")],
        [{"unit_id": "u1", "via": "llm"}],
        "completed")
    # the seeder's marginality is UNKNOWABLE today — it is
    # labeled no_effect (nothing it produced was used), and
    # the reserved labels never appear from this folder
    assert rows[0]["contribution"] == NO_EFFECT
    assert all(r["contribution"] not in (MARGINAL, REDUNDANT)
               for r in rows)
