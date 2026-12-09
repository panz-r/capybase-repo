"""A conflict marker must be tested on the physical line, before the
backslash-continuation join, in Family B.

The join that assembles a ``\\``-continued logical line ran before the
marker check, so a marker line that continued a statement was tested as
its JOINED text (``total = one + <<<<<<< head``) — which cannot start with
a marker — and the marker went unrecognized. A conflict that splits a
continued statement then left the open units unclosed: they absorbed the
marker region and the other side's lines into their spans and bodies, the
text the model is shown.
"""

import capybase.adapters.abstract_parser as ap


def test_marker_on_a_joined_continuation_line_closes_units():
    src = (
        "def alpha():\n"
        "    total = one + \\\n"
        "<<<<<<< head\n"
        "    total = two\n"
        ">>>>>>> head\n"
        "    return total\n"
    )
    ir = ap.parse_family_b(src)
    alpha = next((u for u in ir.units if u.name == "alpha"), None)
    assert alpha is not None, "alpha must parse"
    assert "<<<<<<<" not in alpha.body, (
        f"the marker line must close alpha, not be absorbed into its body; "
        f"got body={alpha.body!r}"
    )
    assert "total = two" not in alpha.body, alpha.body


def test_control_continuation_join_still_works():
    """Control: a backslash-continued statement without a marker keeps
    joining, and the wrapped signature still classifies."""
    src = (
        "def beta(a, \\\n"
        "         b):\n"
        "    return a + b\n"
    )
    ir = ap.parse_family_b(src)
    beta = next((u for u in ir.units if u.name == "beta"), None)
    assert beta is not None, "beta must parse (join produced the def line)"
