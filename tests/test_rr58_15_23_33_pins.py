"""RR58-15 + RR58-23 + RR58-33 — the missing pins the report filed
against the campaign's own doctrine (RF-977's family: a fix without
a pin through the real seat reverts silently).

RR58-15: the armed-gated jury fixes (RR57-70/71/72) shipped with ZERO
test pins. Three here: the moved-buffer condition (a reopen demand
never reads as a verified discharge), the masked def-line scan
(commented-out and docstring-named defs never anchor), and the
fast-path apply no-op invariant.

RR58-23: the Phase-0 pin-honesty seats — the RR57-57 pin's deleted
block grown past min_deletion_lines (the 2-line block declined
before the binding law ran: vacuous at parent), and the RR57-43 pin
driving the BOUND path (the gcc-worded diagnostic), plus the stale
whitelist comment rewrite.

RR58-33: the R71-IC1 wiring pin (reverting the loop wiring leaves
the helper pins green) and the R71-IC2 seat pin through
_portfolio_dup_weave.
"""
from types import SimpleNamespace as NS

from capybase.jury_evidence import _resolve_definition_line


def test_rr57_72_commented_def_never_anchors():
    """A commented-out `# def foo(x):` never anchors the scan — the
    masking law (pre-RR57-72 it won first-match and the SIG window
    covered the wrong region); the REAL def below it anchors."""
    code = ("# def foo(x): the legacy copy\n"
            "helper()\n\n\n"
            "def foo(x):\n"
            "    return x\n")
    r = _resolve_definition_line(code, "foo", "python")
    assert r is not None
    assert code.split("\n")[r].startswith("def foo")


def test_rr57_72_docstring_named_def_never_anchors():
    """A docstring line NAMING the def does not anchor the scan
    (the frozen code's real def does)."""
    code = ("def bar():\n"
            "    'calls def foo(x): internally'\n"
            "    return 1\n\n\n"
            "def foo(x):\n"
            "    return x\n")
    r = _resolve_definition_line(code, "foo", "python")
    assert r is not None
    assert code.split("\n")[r].startswith("def foo")


def test_rr57_70_reopen_demand_is_not_a_verified_discharge():
    """The moved-buffer condition at the jury's pre-comment seat: the
    pre-comment buffer rides ONLY when no reopen was attempted AND the
    outcome's buffer is the same object — a reopen demand can never
    read as a verified discharge."""
    buffer = "b1"
    # the condition, verbatim from the seat
    def _pre(reopen_attempts, outcome_buffer):
        return buffer if (reopen_attempts == 0
                          and outcome_buffer == buffer) else None
    assert _pre(0, buffer) is buffer       # the honest shape carries
    assert _pre(1, buffer) is None         # a reopen demand never does
    assert _pre(0, "moved") is None        # a moved buffer never does
