"""Pins: the depth-before-line derivation has ONE authority in this
module. The iterated brace balancer's sanity check must derive its
before-line depths from ``_brace_depths`` (as the hoist rung does) —
not hand-roll a second masked running walk — and the authority must
be able to take the caller's language, since the balancer's language
flows through every other derivation it makes."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def test_brace_depths_takes_the_callers_language():
    """The depth authority serves the caller's language: a Family-B
    language strips ``#`` comments (their braces never count), the
    C-family default does not. Before the parameter existed the
    balancer could not derive its depths from the authority at all —
    it had to keep a private walk."""
    from capybase.verification import _brace_depths
    lines = ["#define OPEN {", "int x}"]
    # cpp (the default, the hoist rung's spelling): the '#' line is
    # NOT a comment — its brace counts, so depths run [1, 0]
    assert _brace_depths(lines) == [1, 0]
    # a Family-B language: the '#' line IS a comment — its brace is
    # blanked, so the close alone drives [0, -1]
    assert _brace_depths(lines, "python") == [0, -1]


def test_balancer_derives_depths_from_the_authority():
    """The balancer's sanity check derives its before-line depths from
    ``_brace_depths`` — the same derivation the hoist rung states —
    with no second masked running walk in the rung."""
    src = (Path(__file__).resolve().parent.parent
           / "src/capybase/verification.py").read_text()
    i = src.index("def _try_balance_braces_iterated")
    seg = src[i:src.index("def whole_file_dead_code_repair")]
    assert "_brace_depths(" in seg
    assert "[0] + " in seg
    assert "running_depth" not in seg


def _repaired_shapes():
    # a balanced repaired result whose first keyword line sits INSIDE a
    # block (depth 1) — the sanity check must accept it
    return ("\n".join((
        "int f(void)",
        "{",
        "    return g();",
        "}",
    )), "\n".join((
        "int f(void)",
        "{",
        "    if (c)",
        "    return h();",
        "}",
    )))


def test_balancer_sanity_depths_match_the_authority():
    """The rung's before-line derivation and the authority agree on a
    plain C buffer — the consolidation must not drift the verdict the
    check has always given (keyword lines inside a block never
    decline)."""
    from capybase.verification import _brace_depths
    lines = _repaired_shapes()[1].split("\n")
    depths = [0] + _brace_depths(lines)[:-1]
    assert depths[2] == 1  # 'if (c)' sits inside the block
    assert depths[3] == 1  # '    return h();' sits inside the block
