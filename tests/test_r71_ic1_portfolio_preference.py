"""The portfolio's pick among the whole-file sides that build.

The cross-unit side portfolio took the FIRST passing side —
current-first by construction — and a deletion-heavy side compiles
VACUOUSLY (one recorded case's pre-continue build was literally
`true`), so the side that kept the conflict's content never got a
chance while the collapse adjudication and the add-add consult both
pointed at it. The pick waited on a config field no section defined,
and stood at the first passer in every live run.

Now the first passer with a union share of at least half wins; else
the highest-share passer: among takes that all compile, content
preservation wins.
"""
import inspect

import capybase.orchestrator as orch_mod
from capybase.orchestrator import _pick_portfolio_side


def test_a_healthy_first_passer_wins():
    """A first passer with at least half the union is taken at once: no
    preference churn on healthy takes."""
    passers = [("current", 0.75), ("replayed", 0.90)]
    assert _pick_portfolio_side(passers) is passers[0]


def test_a_vacuous_first_passer_loses_to_content():
    """The recorded shape: current passes vacuously (a share of 0.04 —
    a small skeleton under a build gate that is literally `true`)
    while replayed carries the conflict union; the content is taken."""
    passers = [("current", 0.04), ("replayed", 0.96)]
    pick = _pick_portfolio_side(passers)
    assert pick[0] == "replayed" and pick[1] == 0.96


def test_when_every_passer_is_poor_the_least_poor_is_taken():
    passers = [("current", 0.10), ("replayed", 0.30)]
    pick = _pick_portfolio_side(passers)
    assert pick[0] == "replayed" and pick[1] == 0.30


def test_no_passers_declines():
    assert _pick_portfolio_side([]) is None


def test_the_pick_takes_no_flag():
    """The pick has one law. It had a second argument that kept the
    first-passer order when it was false, and the loop read a config
    field to pass it; no section defined the field, so the first-passer
    order stood in every live run."""
    assert list(inspect.signature(_pick_portfolio_side).parameters) == ["passing"]
    src = inspect.getsource(orch_mod)
    assert "takeover_union_bar" not in src
    assert "CAPYBASE_TAKEOVER_UNION_BAR" not in src
