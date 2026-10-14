"""M12-7 (S30-50): THE REDECLARATION RUNG — gcc's 'redeclaration of
X' (the interlocked merge's duplicate block; the S30-49 live
specimen's invariant), joining the file gate's second-chance ladder.
The eradication is ONE implementation (moved from the orchestrator's
flip-rescue to verification.py — the repair family's home) with BOTH
diagnostic shapes gated (the validator's 'defined more than once'
and gcc's 'redeclaration of'); the flip-rescue delegates through a
thin wrapper so the two callers cannot drift."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.verification import (  # noqa: E402
    _try_eradicate_duplicate_definitions,
)

# the FUNCTION shape (the finder's coverage)
DUP = (
    "int f() { return 1; }\n"
    "int f() { return 2; }\n"
    "int tail() { return 3; }\n")

# the LOCAL-VARIABLE shape (the S30-49 live specimen — the
# error-driven line cut's territory, outside the finder's coverage)
LOCAL = (
    "void outer() {\n"
    "    duckdb::vector<MatcherToken> tokens;\n"
    "    int state = 1;\n"
    "    duckdb::vector<MatcherToken> tokens;\n"
    "}\n"
    "int tail() { return 2; }\n")


def test_the_redeclaration_shape_fires():
    # the LOCAL shape: the error's line names the later declaration
    err = ("x.cpp:4:5: error: redeclaration of "
           "'duckdb::vector<duckdb::MatcherToken> tokens'")
    out = _try_eradicate_duplicate_definitions(LOCAL, err, "cpp")
    assert out is not None
    assert out.count("tokens;") == 1          # the later cut
    assert "int state = 1;" in out            # the neighbors intact
    assert "int tail() { return 2; }" in out
    # the FUNCTION shape (the finder)
    err2 = ("x.cpp:2:1: error: redefinition of 'int f()' "
            "(redeclaration of 'int f()')")
    out2 = _try_eradicate_duplicate_definitions(DUP, err2, "cpp")
    assert out2 is not None
    assert out2.count("int f()") == 1
    assert "return 2" not in out2             # the later cut


def test_both_message_shapes_gate():
    from capybase.adapters import structural
    if not structural.is_available("cpp"):
        import pytest
        pytest.skip("abstract parser unavailable")
    for msg in ("line 3: method 'x' defined more than once",):
        out = _try_eradicate_duplicate_definitions(DUP, msg, "cpp")
        assert out is not None, msg
    # a redeclaration with no line anchor declines on a text the
    # FINDER cannot help either (never guess); on DUP the finder
    # legitimately fires without a line
    assert _try_eradicate_duplicate_definitions(
        LOCAL, "redeclaration of 'int y'", "cpp") is None
    assert _try_eradicate_duplicate_definitions(
        DUP, "redeclaration of 'int y'", "cpp") is not None
    # neither shape -> None
    assert _try_eradicate_duplicate_definitions(
        DUP, "unrelated error", "cpp") is None


def test_the_flip_wrapper_delegates():
    from types import SimpleNamespace

    from capybase.orchestrator import _flip_dup_eradication
    err = ("x.cpp:2:5: error: redeclaration of "
           "'duckdb::vector<MatcherToken> tokens'")
    out = _flip_dup_eradication(
        "cpp", LOCAL, [SimpleNamespace(message=err)])
    assert out is not None and out.count("tokens;") == 1


def test_the_wrapper_anchors_per_failure():
    """S30-50b: joining the failure messages would let the line cut's
    :line: anchor come from a DIFFERENT failure (a syntax error at
    :55: beside the redeclaration at :40: — the wrong line cut). The
    wrapper anchors on the first redeclaration-bearing message."""
    from types import SimpleNamespace

    from capybase.orchestrator import _flip_dup_eradication
    failures = [
        SimpleNamespace(message="x.cpp:55:2: error: expected ';'"),
        SimpleNamespace(message="x.cpp:4:5: error: redeclaration of "
                                 "'duckdb::vector<MatcherToken> tokens'"),
    ]
    out = _flip_dup_eradication("cpp", LOCAL, failures)
    assert out is not None
    assert out.count("tokens;") == 1        # line 4 cut, not 55
    assert "int state = 1;" in out
